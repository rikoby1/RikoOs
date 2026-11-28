//! Minimal AMD64 PE TLS vector and a scoped Linux GS base.
use std::alloc::{alloc, dealloc, Layout};
use std::ptr::NonNull;

const MAX_SLOTS: usize = 1024;
const MAX_TEMPLATE: usize = 16 * 1024 * 1024;

#[repr(C)]
struct Teb {
    prefix: [usize; 6],
    self_address: usize,
    reserved: [usize; 4],
    tls_vector: usize,
}

const _: () = {
    assert!(std::mem::offset_of!(Teb, self_address) == 0x30);
    assert!(std::mem::offset_of!(Teb, tls_vector) == 0x58);
};

struct StaticTls {
    block: NonNull<u8>,
    layout: Layout,
    // GS and the TEB point into these allocations. Their addresses stay stable.
    teb: Box<Teb>,
    _vector: Box<[usize]>,
}

impl StaticTls {
    fn new(template: &[u8], slot: usize, alignment: usize) -> Option<Self> {
        if slot >= MAX_SLOTS || template.len() > MAX_TEMPLATE || alignment > 8192 {
            return None;
        }
        let layout = Layout::from_size_align(template.len().max(1), alignment).ok()?;
        let block = NonNull::new(unsafe { alloc(layout) })?;
        unsafe {
            if template.is_empty() {
                block.as_ptr().write(0);
            } else {
                std::ptr::copy_nonoverlapping(template.as_ptr(), block.as_ptr(), template.len());
            }
        }
        let mut vector = vec![0; slot + 1].into_boxed_slice();
        vector[slot] = block.as_ptr() as usize;
        let mut teb = Box::new(Teb {
            prefix: [0; 6],
            self_address: 0,
            reserved: [0; 4],
            tls_vector: vector.as_ptr() as usize,
        });
        teb.self_address = std::ptr::from_ref(teb.as_ref()) as usize;
        Some(Self {
            block,
            layout,
            teb,
            _vector: vector,
        })
    }

    fn gs_base(&self) -> usize {
        self.teb.self_address
    }
}

impl Drop for StaticTls {
    fn drop(&mut self) {
        unsafe { dealloc(self.block.as_ptr(), self.layout) };
    }
}

#[cfg(target_os = "linux")]
mod linux {
    use std::io;
    use std::os::raw::c_long;

    use super::StaticTls;

    const SYS_ARCH_PRCTL: c_long = 158;
    const ARCH_SET_GS: c_long = 0x1001;
    const ARCH_GET_GS: c_long = 0x1004;

    extern "C" {
        fn syscall(number: c_long, ...) -> c_long;
    }

    fn get_gs() -> io::Result<usize> {
        let mut value = 0usize;
        let result = unsafe { syscall(SYS_ARCH_PRCTL, ARCH_GET_GS, &mut value as *mut usize) };
        if result == 0 {
            Ok(value)
        } else {
            Err(io::Error::last_os_error())
        }
    }

    fn set_gs(value: usize) -> io::Result<()> {
        let result = unsafe { syscall(SYS_ARCH_PRCTL, ARCH_SET_GS, value) };
        if result == 0 {
            Ok(())
        } else {
            Err(io::Error::last_os_error())
        }
    }

    struct Restore {
        old_base: usize,
        tls: Option<StaticTls>,
    }

    impl Restore {
        fn finish(&mut self) -> io::Result<()> {
            if let Some(tls) = self.tls.take() {
                if let Err(error) = set_gs(self.old_base) {
                    // Keep any memory still addressed by GS alive, even if restoration fails.
                    std::mem::forget(tls);
                    return Err(error);
                }
            }
            Ok(())
        }
    }

    impl Drop for Restore {
        fn drop(&mut self) {
            let _ = self.finish();
        }
    }

    pub(super) fn with_gs<T>(tls: StaticTls, run: impl FnOnce() -> T) -> io::Result<T> {
        let old_base = get_gs()?;
        set_gs(tls.gs_base())?;
        let mut restore = Restore {
            old_base,
            tls: Some(tls),
        };
        let result = run();
        restore.finish()?;
        Ok(result)
    }
}

/// The caller supplies a readable, prepared and relocated PE TLS template.
#[cfg(target_os = "linux")]
pub unsafe fn execute(
    template: *const u8,
    size: usize,
    slot: usize,
    alignment: usize,
    run: impl FnOnce() -> u32,
) -> u32 {
    if template.is_null() || size > MAX_TEMPLATE || slot >= MAX_SLOTS {
        return 0x8007_0057;
    }
    let bytes = unsafe { std::slice::from_raw_parts(template, size) };
    let Some(tls) = StaticTls::new(bytes, slot, alignment) else {
        return 0x8007_0057;
    };
    linux::with_gs(tls, run).unwrap_or_else(|error| {
        let errno = error
            .raw_os_error()
            .filter(|value| (1..=65535).contains(value));
        errno.map_or(0x8000_4005, |value| 0x8007_0000 | value as u32)
    })
}

pub fn probe() -> bool {
    let template = b"seed\0\0";
    let (Some(first), Some(second)) = (
        StaticTls::new(template, 9, 64),
        StaticTls::new(template, 9, 64),
    ) else {
        return false;
    };
    let tls_at = |tls: &StaticTls| {
        let teb = tls.gs_base() as *const u8;
        let vector = unsafe { teb.add(0x58).cast::<*const *mut u8>().read() };
        unsafe { vector.add(9).read() }
    };
    let a = tls_at(&first);
    let b = tls_at(&second);
    if a == b || a as usize % 64 != 0 || b as usize % 64 != 0 {
        return false;
    }
    unsafe {
        a.add(4).write(3);
    }
    let isolated = unsafe {
        std::slice::from_raw_parts(a, 6) == b"seed\x03\0"
            && std::slice::from_raw_parts(b, 6) == template
    };
    isolated
        && StaticTls::new(template, MAX_SLOTS, 64).is_none()
        && StaticTls::new(template, 9, 3).is_none()
}
