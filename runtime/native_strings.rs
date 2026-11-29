//! Win64 CRT buffer and NUL-terminated string primitives.
use std::ptr;

unsafe extern "win64" fn memchr(source: *const u8, value: i32, count: usize) -> *const u8 {
    if count == 0 {
        return ptr::null();
    }
    let bytes = unsafe { std::slice::from_raw_parts(source, count) };
    bytes.iter().position(|&byte| byte == value as u8)
        .map_or(ptr::null(), |index| source.wrapping_add(index))
}

unsafe extern "win64" fn memcmp(left: *const u8, right: *const u8, count: usize) -> i32 {
    if count == 0 {
        return 0;
    }
    let left = unsafe { std::slice::from_raw_parts(left, count) };
    let right = unsafe { std::slice::from_raw_parts(right, count) };
    left.cmp(right) as i32
}

unsafe fn length<T: Copy + Eq + Default>(source: *const T, limit: usize) -> usize {
    (0..limit).take_while(|&index| unsafe { source.add(index).read() } != T::default()).count()
}

unsafe fn compare<T: Copy + Ord + Default>(left: *const T, right: *const T, limit: usize) -> i32 {
    for index in 0..limit {
        let a = unsafe { left.add(index).read() };
        let b = unsafe { right.add(index).read() };
        let order = a.cmp(&b);
        if !order.is_eq() || a == T::default() {
            return order as i32;
        }
    }
    0
}

unsafe extern "win64" fn strcmp(left: *const u8, right: *const u8) -> i32 {
    unsafe { compare(left, right, usize::MAX) }
}

unsafe extern "win64" fn strlen(source: *const u8) -> usize {
    unsafe { length(source, usize::MAX) }
}

unsafe extern "win64" fn strncmp(left: *const u8, right: *const u8, limit: usize) -> i32 {
    unsafe { compare(left, right, limit) }
}

// Windows wchar_t is a 16-bit code unit, including on the Linux host.
unsafe extern "win64" fn wcscmp(left: *const u16, right: *const u16) -> i32 {
    unsafe { compare(left, right, usize::MAX) }
}

unsafe extern "win64" fn wcslen(source: *const u16) -> usize {
    unsafe { length(source, usize::MAX) }
}

unsafe extern "win64" fn wcsnlen(source: *const u16, limit: usize) -> usize {
    unsafe { length(source, limit) }
}

unsafe extern "win64" fn wcsrchr(source: *const u16, value: u16) -> *const u16 {
    let mut match_at = ptr::null();
    let mut cursor = source;
    loop {
        let unit = unsafe { cursor.read() };
        if unit == value {
            match_at = cursor;
        }
        if unit == 0 {
            return match_at;
        }
        cursor = unsafe { cursor.add(1) };
    }
}

unsafe extern "win64" fn wcsncpy(target: *mut u16, source: *const u16, limit: usize) -> *mut u16 {
    if limit != 0 {
        let copied = unsafe { length(source, limit) };
        unsafe {
            ptr::copy_nonoverlapping(source, target, copied);
            target.add(copied).write_bytes(0, limit - copied);
        }
    }
    target
}

unsafe fn first_matching_byte(source: *const u8, chars: *const u8) -> usize {
    let mut present = [false; 256];
    let n = unsafe { length(chars, usize::MAX) };
    for &byte in unsafe { std::slice::from_raw_parts(chars, n) } {
        present[byte as usize] = true;
    }
    present[0] = true; // End of string is also a search boundary.
    (0..usize::MAX).find(|&i| present[unsafe { source.add(i).read() } as usize]).unwrap()
}

unsafe extern "win64" fn strcspn(source: *const u8, chars: *const u8) -> usize {
    unsafe { first_matching_byte(source, chars) }
}

unsafe extern "win64" fn strpbrk(source: *const u8, chars: *const u8) -> *const u8 {
    let matched = unsafe { source.add(first_matching_byte(source, chars)) };
    if unsafe { matched.read() } == 0 { ptr::null() } else { matched }
}

unsafe extern "win64" fn strcpy(target: *mut u8, source: *const u8) -> *mut u8 {
    let count = unsafe { length(source, usize::MAX) } + 1;
    unsafe { ptr::copy_nonoverlapping(source, target, count) };
    target
}

unsafe extern "win64" fn strcat(target: *mut u8, source: *const u8) -> *mut u8 {
    let end = unsafe { target.add(length(target, usize::MAX)) };
    unsafe { strcpy(end, source) };
    target
}

unsafe extern "win64" fn strncpy(target: *mut u8, source: *const u8, limit: usize) -> *mut u8 {
    if limit != 0 {
        let count = unsafe { length(source, limit) };
        unsafe {
            ptr::copy_nonoverlapping(source, target, count);
            target.add(count).write_bytes(0, limit - count);
        }
    }
    target
}

unsafe extern "win64" fn strncat(target: *mut u8, source: *const u8, limit: usize) -> *mut u8 {
    let end = unsafe { target.add(length(target, usize::MAX)) };
    if limit != 0 {
        let count = unsafe { length(source, limit) };
        unsafe {
            ptr::copy_nonoverlapping(source, end, count);
            end.add(count).write(0);
        }
    }
    target
}

pub fn address(id: u32) -> usize {
    match id {
        161 => memchr as *const () as usize,
        162 => memcmp as *const () as usize,
        163 => wcsrchr as *const () as usize,
        164 => strcmp as *const () as usize,
        165 => strlen as *const () as usize,
        166 => strncmp as *const () as usize,
        167 => wcscmp as *const () as usize,
        168 => wcslen as *const () as usize,
        169 => wcsncpy as *const () as usize,
        170 => wcsnlen as *const () as usize,
        178 => strcspn as *const () as usize,
        179 => strpbrk as *const () as usize,
        180 => strcpy as *const () as usize,
        181 => strcat as *const () as usize,
        182 => strncpy as *const () as usize,
        187 => strncat as *const () as usize,
        _ => 0,
    }
}
