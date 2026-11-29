//! Win64 CRT integer conversion with Windows-sized long and guest errno.
use super::native_crt;
use std::ptr;

const EINVAL: i32 = 22;
const ERANGE: i32 = 34;

unsafe fn parse(source: *const u8, end: *mut *const u8, base: i32, max: u64, signed: bool) -> u64 {
    if !end.is_null() {
        unsafe { end.write_unaligned(source) };
    }
    if source.is_null() || (base != 0 && !(2..=36).contains(&base)) {
        native_crt::set_errno(EINVAL);
        return 0;
    }

    let mut cursor = source;
    while matches!(unsafe { cursor.read() }, b' ' | 9..=13) {
        cursor = unsafe { cursor.add(1) };
    }
    let sign = unsafe { cursor.read() };
    let negative = sign == b'-';
    if matches!(sign, b'+' | b'-') {
        cursor = unsafe { cursor.add(1) };
    }
    let starts_with_zero = unsafe { cursor.read() } == b'0';
    let hexadecimal = starts_with_zero && matches!(unsafe { cursor.add(1).read() }, b'x' | b'X');
    let radix = match base {
        0 if hexadecimal => 16,
        0 if starts_with_zero => 8,
        0 => 10,
        known => known as u32,
    };
    if hexadecimal && radix == 16 {
        cursor = unsafe { cursor.add(2) };
    }

    let first = cursor;
    let limit = max + u64::from(signed && negative);
    let (cutoff, remainder) = (limit / u64::from(radix), limit % u64::from(radix));
    let mut value = 0;
    let mut overflow = false;
    while let Some(digit) = char::from(unsafe { cursor.read() }).to_digit(radix).map(u64::from) {
        if value > cutoff || (value == cutoff && digit > remainder) {
            overflow = true;
        }
        if !overflow {
            value = value * u64::from(radix) + digit;
        }
        cursor = unsafe { cursor.add(1) };
    }
    if cursor == first {
        return 0;
    }
    if !end.is_null() {
        unsafe { end.write_unaligned(cursor) };
    }
    if overflow {
        native_crt::set_errno(ERANGE);
        return if signed && negative { limit.wrapping_neg() } else { limit };
    }
    if negative { value.wrapping_neg() } else { value }
}

macro_rules! conversion {
    ($name:ident, $result:ty, $signed:expr) => {
        unsafe extern "win64" fn $name(source: *const u8, end: *mut *const u8, base: i32) -> $result {
            unsafe { parse(source, end, base, <$result>::MAX as u64, $signed) as $result }
        }
    };
}

conversion!(strtol, i32, true);
conversion!(strtoul, u32, false);
conversion!(strtoll, i64, true);
conversion!(strtoull, u64, false);

unsafe extern "win64" fn atoi(source: *const u8) -> i32 {
    unsafe { strtol(source, ptr::null_mut(), 10) }
}

unsafe extern "win64" fn atoll(source: *const u8) -> i64 {
    unsafe { strtoll(source, ptr::null_mut(), 10) }
}

pub fn address(id: u32) -> usize {
    match id {
        188 => strtol as *const () as usize,
        189 => strtoul as *const () as usize,
        190 | 192 => strtoll as *const () as usize,
        191 | 193 => strtoull as *const () as usize,
        194 | 195 => atoi as *const () as usize,
        196 => atoll as *const () as usize,
        _ => 0,
    }
}
