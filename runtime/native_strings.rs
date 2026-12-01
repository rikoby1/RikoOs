//! Win64 CRT buffer and NUL-terminated string primitives.
use std::ptr;

const EINVAL: i32 = 22;
const ERANGE: i32 = 34;
const ENOMEM: i32 = 12;
const STRUNCATE: i32 = 80;

fn set_error(error: i32) -> i32 {
    super::native_crt::set_errno(error);
    error
}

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

unsafe fn compare<T: Copy + Ord + Default>(
    left: *const T, right: *const T, limit: usize, normalize: impl Fn(T) -> T,
) -> i32 {
    for index in 0..limit {
        let a = unsafe { left.add(index).read() };
        let b = unsafe { right.add(index).read() };
        let order = normalize(a).cmp(&normalize(b));
        if !order.is_eq() || a == T::default() {
            return order as i32;
        }
    }
    0
}

unsafe extern "win64" fn strcmp(left: *const u8, right: *const u8) -> i32 {
    unsafe { compare(left, right, usize::MAX, std::convert::identity) }
}

unsafe extern "win64" fn strlen(source: *const u8) -> usize {
    unsafe { length(source, usize::MAX) }
}

unsafe extern "win64" fn strncmp(left: *const u8, right: *const u8, limit: usize) -> i32 {
    unsafe { compare(left, right, limit, std::convert::identity) }
}

unsafe extern "win64" fn stricmp(left: *const u8, right: *const u8) -> i32 {
    unsafe { strnicmp(left, right, usize::MAX) }
}

unsafe extern "win64" fn strnicmp(left: *const u8, right: *const u8, limit: usize) -> i32 {
    unsafe { compare(left, right, limit, |byte| byte.to_ascii_lowercase()) }
}

unsafe extern "win64" fn wcsnicmp(left: *const u16, right: *const u16, limit: usize) -> i32 {
    unsafe {
        compare(left, right, limit, |unit| {
            if (65..=90).contains(&unit) { unit + 32 } else { unit }
        })
    }
}

// Windows wchar_t is a 16-bit code unit, including on the Linux host.
unsafe extern "win64" fn wcscmp(left: *const u16, right: *const u16) -> i32 {
    unsafe { compare(left, right, usize::MAX, std::convert::identity) }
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

unsafe fn tokenize<T: Copy + Eq + Default>(
    source: *mut T, delimiters: *const T, context: *mut *mut T,
) -> *mut T {
    if delimiters.is_null() || context.is_null() {
        super::native_crt::set_errno(22);
        return ptr::null_mut();
    }
    let mut cursor = if source.is_null() { unsafe { context.read_unaligned() } } else { source };
    if cursor.is_null() {
        super::native_crt::set_errno(22);
        return ptr::null_mut();
    }
    let delimiters = unsafe { std::slice::from_raw_parts(delimiters, length(delimiters, usize::MAX)) };
    while delimiters.contains(&unsafe { cursor.read() }) {
        cursor = unsafe { cursor.add(1) };
    }
    let first = cursor;
    loop {
        let item = unsafe { cursor.read() };
        if item == T::default() {
            break;
        }
        if delimiters.contains(&item) {
            unsafe { cursor.write(T::default()) };
            cursor = unsafe { cursor.add(1) };
            break;
        }
        cursor = unsafe { cursor.add(1) };
    }
    unsafe { context.write_unaligned(cursor) };
    if first == cursor { ptr::null_mut() } else { first }
}

unsafe extern "win64" fn strtok_s(source: *mut u8, delimiters: *const u8, context: *mut *mut u8) -> *mut u8 {
    unsafe { tokenize(source, delimiters, context) }
}

unsafe extern "win64" fn wcstok_s(source: *mut u16, delimiters: *const u16, context: *mut *mut u16) -> *mut u16 {
    unsafe { tokenize(source, delimiters, context) }
}

unsafe fn checked_copy<T: Copy + Eq + Default>(
    target: *mut T, capacity: usize, source: *const T, append: bool,
) -> i32 {
    if target.is_null() || capacity == 0 {
        return set_error(EINVAL);
    }
    if source.is_null() {
        unsafe { target.write(T::default()) };
        return set_error(EINVAL);
    }
    let first = if append { unsafe { length(target, capacity) } } else { 0 };
    if first == capacity {
        unsafe { target.write(T::default()) };
        return set_error(EINVAL);
    }
    for destination in first..capacity {
        let unit = unsafe { source.add(destination - first).read() };
        unsafe { target.add(destination).write(unit) };
        if unit == T::default() {
            return 0;
        }
    }
    unsafe { target.write(T::default()) };
    set_error(ERANGE)
}

unsafe extern "win64" fn strcpy_s(target: *mut u8, capacity: usize, source: *const u8) -> i32 {
    unsafe { checked_copy(target, capacity, source, false) }
}

unsafe extern "win64" fn strcat_s(target: *mut u8, capacity: usize, source: *const u8) -> i32 {
    unsafe { checked_copy(target, capacity, source, true) }
}

unsafe extern "win64" fn wcscpy_s(target: *mut u16, capacity: usize, source: *const u16) -> i32 {
    unsafe { checked_copy(target, capacity, source, false) }
}

unsafe extern "win64" fn wcscat_s(target: *mut u16, capacity: usize, source: *const u16) -> i32 {
    unsafe { checked_copy(target, capacity, source, true) }
}

unsafe extern "win64" fn strncpy_s(
    target: *mut u8, capacity: usize, source: *const u8, count: usize,
) -> i32 {
    if target.is_null() || capacity == 0 {
        return if target.is_null() && capacity == 0 && count == 0 { 0 } else { set_error(EINVAL) };
    }
    if count == 0 || source.is_null() {
        unsafe { target.write(0) };
        return if count == 0 { 0 } else { set_error(EINVAL) };
    }
    let truncate = count == usize::MAX;
    let copy_limit = if truncate { capacity - 1 } else { capacity.min(count) };
    for index in 0..copy_limit {
        let byte = unsafe { source.add(index).read() };
        unsafe { target.add(index).write(byte) };
        if byte == 0 { return 0; }
    }
    if truncate {
        unsafe { target.add(copy_limit).write(0) };
        return if unsafe { source.add(copy_limit).read() } == 0 { 0 } else { STRUNCATE };
    }
    if copy_limit < capacity {
        unsafe { target.add(copy_limit).write(0) };
        return 0;
    }
    unsafe { target.write(0) };
    set_error(ERANGE)
}

unsafe extern "win64" fn wcsdup(source: *const u16) -> *mut u16 {
    if source.is_null() {
        return ptr::null_mut();
    }
    let units = unsafe { length(source, usize::MAX) };
    let Some(bytes) = units.checked_add(1).and_then(|count| count.checked_mul(2)) else {
        set_error(ENOMEM);
        return ptr::null_mut();
    };
    let target = super::native_crt::allocate(bytes, false) as *mut u16;
    if !target.is_null() {
        unsafe { ptr::copy_nonoverlapping(source, target, bytes / 2) };
    }
    target
}

unsafe fn collate(left: *const u16, right: *const u16, insensitive: bool) -> i32 {
    if left.is_null() || right.is_null() {
        set_error(EINVAL);
        return i32::MAX; // _NLSCMPERROR
    }
    if insensitive {
        unsafe { wcsnicmp(left, right, usize::MAX) }
    } else {
        unsafe { wcscmp(left, right) }
    }
}

unsafe extern "win64" fn wcscoll(left: *const u16, right: *const u16) -> i32 {
    unsafe { collate(left, right, false) }
}

unsafe extern "win64" fn wcsicoll(left: *const u16, right: *const u16) -> i32 {
    unsafe { collate(left, right, true) }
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
        199 => stricmp as *const () as usize,
        200 => strnicmp as *const () as usize,
        201 => wcsnicmp as *const () as usize,
        203 => strtok_s as *const () as usize,
        204 => wcstok_s as *const () as usize,
        205 => strcpy_s as *const () as usize,
        206 => strcat_s as *const () as usize,
        207 => wcscpy_s as *const () as usize,
        208 => wcscat_s as *const () as usize,
        209 => strncpy_s as *const () as usize,
        210 => wcsdup as *const () as usize,
        211 => wcscoll as *const () as usize,
        212 => wcsicoll as *const () as usize,
        _ => 0,
    }
}
