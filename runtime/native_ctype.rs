//! CRT character classification in the guest's initial C locale.
macro_rules! predicate {
    ($name:ident, $test:expr) => {
        extern "win64" fn $name(value: i32) -> i32 {
            i32::from(u8::try_from(value).is_ok_and($test))
        }
    };
}

predicate!(isalnum, |b: u8| b.is_ascii_alphanumeric());
predicate!(isalpha, |b: u8| b.is_ascii_alphabetic());
predicate!(isdigit, |b: u8| b.is_ascii_digit());
predicate!(islower, |b: u8| b.is_ascii_lowercase());
predicate!(isupper, |b: u8| b.is_ascii_uppercase());
predicate!(isspace, |b: u8| matches!(b, b' ' | 9..=13));
predicate!(isxdigit, |b: u8| b.is_ascii_hexdigit());

extern "win64" fn tolower(value: i32) -> i32 {
    u8::try_from(value).map_or(value, |b| i32::from(b.to_ascii_lowercase()))
}

extern "win64" fn toupper(value: i32) -> i32 {
    u8::try_from(value).map_or(value, |b| i32::from(b.to_ascii_uppercase()))
}

pub fn address(id: u32) -> usize {
    let function: extern "win64" fn(i32) -> i32 = match id {
        64 => isalnum,
        65 => isalpha,
        66 => isdigit,
        67 => islower,
        68 => isupper,
        69 => isspace,
        70 => isxdigit,
        71 => tolower,
        72 => toupper,
        _ => return 0,
    };
    function as usize
}
