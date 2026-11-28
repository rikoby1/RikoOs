//! Bounded XMem physical-page handle calls backed by the host page registry.
use super::{native_host, native_win32};

const MAX_PAGES: usize = 131072;
const INVALID_PARAMETER: u32 = 87;
const NOT_SUPPORTED: u32 = 50;

fn page_list_size(count: usize) -> Option<usize> {
    (1..=MAX_PAGES).contains(&count).then(|| count * 8)
}

fn failed(error: u32) -> i32 {
    native_win32::set_last_error(error);
    0
}

extern "win64" fn allocate(attributes: u64, count_address: usize, ids: usize) -> i32 {
    if attributes != 0 {
        return failed(NOT_SUPPORTED);
    }
    if !native_win32::writable(count_address, 8) {
        return failed(INVALID_PARAMETER);
    }
    let count = unsafe { std::ptr::read_unaligned(count_address as *const usize) };
    let Some(size) = page_list_size(count) else {
        return failed(INVALID_PARAMETER);
    };
    if !native_win32::writable(ids, size) || (ids < count_address + 8 && count_address < ids + size)
    {
        return failed(INVALID_PARAMETER);
    }
    native_host::invoke(26, &[attributes, count_address as u64, ids as u64], 0) as i32
}

extern "win64" fn free(count: usize, ids: usize) -> i32 {
    if !page_list_size(count).is_some_and(|size| native_win32::writable(ids, size)) {
        return failed(INVALID_PARAMETER);
    }
    native_host::invoke(27, &[count as u64, ids as u64], 0) as i32
}

pub fn address(id: u32) -> usize {
    match id {
        26 => allocate as extern "win64" fn(u64, usize, usize) -> i32 as usize,
        27 => free as extern "win64" fn(usize, usize) -> i32 as usize,
        _ => 0,
    }
}
