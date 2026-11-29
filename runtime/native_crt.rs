//! Native UCRT startup and allocator subset.
use std::cell::Cell;

use super::native_thread;

const EINVAL: i32 = 22;
const ENOMEM: i32 = 12;
const MAX_INITIALIZERS: usize = 4096;

#[derive(Clone, Copy)]
struct ImageRanges {
    code: (usize, usize),
    table: (usize, usize),
}

thread_local! {
    static ERRNO: Cell<i32> = const { Cell::new(0) };
    static IMAGE: Cell<Option<ImageRanges>> = const { Cell::new(None) };
    static INVALID_TABLE: Cell<bool> = const { Cell::new(false) };
}

struct Restore(Option<ImageRanges>, bool);

impl Drop for Restore {
    fn drop(&mut self) {
        IMAGE.with(|image| image.set(self.0));
        INVALID_TABLE.with(|fault| fault.set(self.1));
    }
}

pub fn with_image(code: (usize, usize), table: (usize, usize), run: impl FnOnce() -> u32) -> u32 {
    let image = ImageRanges { code, table };
    let _restore = Restore(
        IMAGE.with(|active| active.replace(Some(image))),
        INVALID_TABLE.with(|fault| fault.replace(false)),
    );
    let result = run();
    if INVALID_TABLE.with(Cell::get) {
        0x8007_0057
    } else {
        result
    }
}

pub fn with_errno<T>(run: impl FnOnce() -> T) -> T {
    struct RestoreErrno(i32);
    impl Drop for RestoreErrno {
        fn drop(&mut self) {
            ERRNO.with(|errno| errno.set(self.0));
        }
    }
    let _restore = RestoreErrno(ERRNO.with(|errno| errno.replace(0)));
    run()
}

pub(super) fn set_errno(value: i32) {
    ERRNO.with(|errno| errno.set(value));
}

pub(super) fn errno_value() -> i32 {
    ERRNO.with(Cell::get)
}

extern "win64" fn errno() -> *mut i32 {
    ERRNO.with(Cell::as_ptr)
}

fn allocate(size: usize, zeroed: bool) -> usize {
    let address = native_thread::allocate_crt(size, zeroed);
    if address == 0 {
        set_errno(ENOMEM);
    }
    address
}

extern "win64" fn malloc(size: usize) -> usize {
    allocate(size, false)
}

extern "win64" fn calloc(count: usize, size: usize) -> usize {
    match count.checked_mul(size) {
        Some(bytes) => allocate(bytes, true),
        None => {
            set_errno(ENOMEM);
            0
        }
    }
}

extern "win64" fn free(address: usize) {
    if !native_thread::release_crt(address) {
        set_errno(EINVAL);
    }
}

extern "win64" fn realloc(address: usize, size: usize) -> usize {
    if address == 0 {
        return malloc(size);
    }
    if size == 0 {
        free(address);
        return 0;
    }
    native_thread::resize_crt(address, size).unwrap_or_else(|error| {
        set_errno(error);
        0
    })
}

fn initializer_table(first: usize, end: usize) -> Option<Vec<usize>> {
    let image = IMAGE.with(Cell::get)?;
    let bytes = end.checked_sub(first)?;
    if first % 8 != 0
        || bytes % 8 != 0
        || bytes / 8 > MAX_INITIALIZERS
        || first < image.table.0
        || end > image.table.1
    {
        return None;
    }
    let entries = unsafe { std::slice::from_raw_parts(first as *const usize, bytes / 8) };
    if entries
        .iter()
        .any(|&address| address != 0 && !(image.code.0..image.code.1).contains(&address))
    {
        return None;
    }
    Some(
        entries
            .iter()
            .copied()
            .filter(|&address| address != 0)
            .collect(),
    )
}

extern "win64" fn initterm_e(first: usize, end: usize) -> i32 {
    let Some(entries) = initializer_table(first, end) else {
        set_errno(EINVAL);
        return EINVAL;
    };
    for address in entries {
        let init: extern "win64" fn() -> i32 = unsafe { std::mem::transmute(address) };
        let result = init();
        if result != 0 {
            return result;
        }
    }
    0
}

extern "win64" fn initterm(first: usize, end: usize) {
    let Some(entries) = initializer_table(first, end) else {
        set_errno(EINVAL);
        INVALID_TABLE.with(|fault| fault.set(true));
        return;
    };
    for address in entries {
        let init: extern "win64" fn() = unsafe { std::mem::transmute(address) };
        init();
    }
}

pub fn address(id: u32) -> usize {
    match id {
        30 => initterm_e as extern "win64" fn(usize, usize) -> i32 as usize,
        31 => initterm as extern "win64" fn(usize, usize) as usize,
        32 => errno as extern "win64" fn() -> *mut i32 as usize,
        33 => malloc as extern "win64" fn(usize) -> usize as usize,
        34 => calloc as extern "win64" fn(usize, usize) -> usize as usize,
        35 => realloc as extern "win64" fn(usize, usize) -> usize as usize,
        36 => free as extern "win64" fn(usize) as usize,
        _ => 0,
    }
}
