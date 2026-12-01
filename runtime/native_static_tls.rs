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

struct Block {
    address: NonNull<u8>,
    layout: Layout,
}

impl Drop for Block {
    fn drop(&mut self) {
        unsafe { dealloc(self.address.as_ptr(), self.layout) };
    }
}

struct StaticTls {
    teb: Box<Teb>,
    vector: Box<[usize]>,
    blocks: Vec<Block>,
}

impl StaticTls {
    fn new() -> Self {
        let vector = vec![0; MAX_SLOTS].into_boxed_slice();
        let mut teb = Box::new(Teb {
            prefix: [0; 6],
            self_address: 0,
            reserved: [0; 4],
            tls_vector: vector.as_ptr() as usize,
        });
        teb.self_address = std::ptr::from_ref(teb.as_ref()) as usize;
        Self {
            teb,
            vector: vector,
            blocks: Vec::new(),
        }
    }

    fn install(&mut self, template: &[u8], slot: usize, alignment: usize) -> Option<()> {
        if *self.vector.get(slot)? != 0 || alignment > 8192 {
            return None;
        }
        let layout = Layout::from_size_align(template.len().max(1), alignment).ok()?;
        let total = self
            .blocks
            .iter()
            .map(|block| block.layout.size())
            .sum::<usize>();
        if layout.size() > MAX_TEMPLATE - total {
            return None;
        }
        let address = NonNull::new(unsafe { alloc(layout) })?;
        unsafe {
            if template.is_empty() {
                address.as_ptr().write(0);
            } else {
                std::ptr::copy_nonoverlapping(template.as_ptr(), address.as_ptr(), template.len());
            }
        }
        self.blocks.push(Block { address, layout });
        self.vector[slot] = address.as_ptr() as usize;
        Some(())
    }

    fn gs_base(&self) -> usize {
        self.teb.self_address
    }
}

#[cfg(target_os = "linux")]
mod linux {
    use std::cell::RefCell;
    use std::io;
    use std::os::raw::c_long;
    use std::sync::Arc;

    use super::StaticTls;

    const SYS_ARCH_PRCTL: c_long = 158;
    const ARCH_SET_GS: c_long = 0x1001;
    const ARCH_GET_GS: c_long = 0x1004;

    pub(super) struct Template {
        pub bytes: Vec<u8>,
        pub slot: usize,
        pub alignment: usize,
    }

    type Templates = Arc<[Template]>;

    thread_local! {
        static ACTIVE: RefCell<Option<Templates>> = const { RefCell::new(None) };
    }

    pub(super) fn run_with_templates(templates: Templates, run: impl FnOnce() -> u32) -> u32 {
        let mut tls = StaticTls::new();
        for input in templates.iter() {
            if tls.install(&input.bytes, input.slot, input.alignment).is_none() {
                return 0x8007_0057;
            }
        }
        struct RestoreTemplates(Option<Templates>);
        impl Drop for RestoreTemplates {
            fn drop(&mut self) {
                ACTIVE.with(|active| active.replace(self.0.take()));
            }
        }
        let _restore = RestoreTemplates(ACTIVE.with(|active| active.replace(Some(templates))));
        with_gs(tls, run).unwrap_or_else(|error| {
            let errno = error.raw_os_error().filter(|value| (1..=65535).contains(value));
            errno.map_or(0x8000_4005, |value| 0x8007_0000 | value as u32)
        })
    }

    pub(super) fn attach_worker(run: impl FnOnce() -> u32 + Send) -> impl FnOnce() -> u32 + Send {
        let templates = ACTIVE.with(|active| active.borrow().clone());
        move || match templates {
            Some(templates) => run_with_templates(templates, run),
            None => run(),
        }
    }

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

/// Prepared and relocated PE TLS template, including zero fill.
#[cfg(target_os = "linux")]
#[repr(C)]
pub struct TlsInput {
    pub template: *const u8,
    pub size: usize,
    pub slot: usize,
    pub alignment: usize,
}

/// All input templates must be readable for their indicated size.
#[cfg(target_os = "linux")]
pub unsafe fn execute(inputs: &[TlsInput], run: impl FnOnce() -> u32) -> u32 {
    let mut templates = Vec::with_capacity(inputs.len());
    let mut remaining = MAX_TEMPLATE;
    for input in inputs {
        if input.template.is_null() || input.size.max(1) > remaining {
            return 0x8007_0057;
        }
        let bytes = unsafe { std::slice::from_raw_parts(input.template, input.size) };
        remaining -= input.size.max(1);
        templates.push(linux::Template { bytes: bytes.to_vec(), slot: input.slot, alignment: input.alignment });
    }
    linux::run_with_templates(templates.into(), run)
}

pub(super) fn attach_worker(run: impl FnOnce() -> u32 + Send) -> impl FnOnce() -> u32 + Send {
    #[cfg(target_os = "linux")]
    return linux::attach_worker(run);
    #[cfg(not(target_os = "linux"))]
    run
}

pub fn probe() -> bool {
    let template = b"seed\0\0";
    let mut first = StaticTls::new();
    let mut second = StaticTls::new();
    if first.install(template, 9, 64).is_none()
        || first.install(b"dll", 1, 16).is_none()
        || second.install(template, 9, 64).is_none()
    {
        return false;
    }
    let tls_at = |tls: &StaticTls, slot: usize| {
        let teb = tls.gs_base() as *const u8;
        let vector = unsafe { teb.add(0x58).cast::<*const *mut u8>().read() };
        unsafe { vector.add(slot).read() }
    };
    let a = tls_at(&first, 9);
    let b = tls_at(&second, 9);
    let dll = tls_at(&first, 1);
    if a == b || a as usize % 64 != 0 || b as usize % 64 != 0 || dll as usize % 16 != 0 {
        return false;
    }
    unsafe { a.add(4).write(3) };
    let isolated = unsafe {
        std::slice::from_raw_parts(a, 6) == b"seed\x03\0"
            && std::slice::from_raw_parts(b, 6) == template
            && std::slice::from_raw_parts(dll, 3) == b"dll"
            && tls_at(&second, 1).is_null()
    };
    isolated
        && first.install(template, 9, 64).is_none()
        && first.install(template, MAX_SLOTS, 64).is_none()
        && first.install(template, 8, 3).is_none()
}
