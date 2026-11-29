//! Win64 CRT floating-point entry points backed by host math.
use super::native_crt;

macro_rules! unary {
    ($guest:ident, $host:ident, $kind:ty, $method:ident, $c_name:literal, $error:expr) => {
        extern "win64" fn $guest(value: $kind) -> $kind {
            let error = ($error)(value);
            if error != 0 {
                native_crt::set_errno(error);
            }
            #[cfg(target_os = "linux")]
            {
                #[link(name = "m")]
                extern "C" {
                    #[link_name = $c_name]
                    fn $host(value: $kind) -> $kind;
                }
                unsafe { $host(value) }
            }
            #[cfg(windows)]
            {
                value.$method()
            }
        }
    };
}

const EDOM: i32 = 33;
const ERANGE: i32 = 34;

fn log_errno(value: f64) -> i32 {
    if value == 0.0 {
        ERANGE
    } else if value < 0.0 {
        EDOM
    } else {
        0
    }
}

unary!(floor, host_floor, f64, floor, "floor", |_| 0);
unary!(floorf, host_floorf, f32, floor, "floorf", |_| 0);
unary!(ceil, host_ceil, f64, ceil, "ceil", |_| 0);
unary!(ceilf, host_ceilf, f32, ceil, "ceilf", |_| 0);
unary!(trunc, host_trunc, f64, trunc, "trunc", |_| 0);
unary!(truncf, host_truncf, f32, trunc, "truncf", |_| 0);
unary!(round, host_round, f64, round, "round", |_| 0);
unary!(roundf, host_roundf, f32, round, "roundf", |_| 0);
unary!(abs, host_fabs, f64, abs, "fabs", |_| 0);
unary!(fabsf, host_fabsf, f32, abs, "fabsf", |_| 0);
unary!(sqrt, host_sqrt, f64, sqrt, "sqrt", |value| if value < 0.0 {
    EDOM
} else {
    0
});
unary!(
    sqrtf,
    host_sqrtf,
    f32,
    sqrt,
    "sqrtf",
    |value| if value < 0.0 { EDOM } else { 0 }
);

unary!(
    acos,
    host_acos,
    f64,
    acos,
    "acos",
    |x: f64| if x.abs() > 1.0 { EDOM } else { 0 }
);
unary!(
    acosf,
    host_acosf,
    f32,
    acos,
    "acosf",
    |x: f32| if x.abs() > 1.0 { EDOM } else { 0 }
);
unary!(
    asin,
    host_asin,
    f64,
    asin,
    "asin",
    |x: f64| if x.abs() > 1.0 { EDOM } else { 0 }
);
unary!(
    asinf,
    host_asinf,
    f32,
    asin,
    "asinf",
    |x: f32| if x.abs() > 1.0 { EDOM } else { 0 }
);
unary!(atan, host_atan, f64, atan, "atan", |_| 0);
unary!(atanf, host_atanf, f32, atan, "atanf", |_| 0);
unary!(cbrtf, host_cbrtf, f32, cbrt, "cbrtf", |_| 0);
unary!(
    cos,
    host_cos,
    f64,
    cos,
    "cos",
    |x: f64| if x.is_infinite() { EDOM } else { 0 }
);
unary!(
    cosf,
    host_cosf,
    f32,
    cos,
    "cosf",
    |x: f32| if x.is_infinite() { EDOM } else { 0 }
);
unary!(
    sin,
    host_sin,
    f64,
    sin,
    "sin",
    |x: f64| if x.is_infinite() { EDOM } else { 0 }
);
unary!(
    sinf,
    host_sinf,
    f32,
    sin,
    "sinf",
    |x: f32| if x.is_infinite() { EDOM } else { 0 }
);
unary!(
    tan,
    host_tan,
    f64,
    tan,
    "tan",
    |x: f64| if x.is_infinite() { EDOM } else { 0 }
);
unary!(
    tanf,
    host_tanf,
    f32,
    tan,
    "tanf",
    |x: f32| if x.is_infinite() { EDOM } else { 0 }
);

unary!(log, host_log, f64, ln, "log", log_errno);
unary!(logf, host_logf, f32, ln, "logf", |x| log_errno(f64::from(
    x
)));
unary!(log2, host_log2, f64, log2, "log2", log_errno);
unary!(log2f, host_log2f, f32, log2, "log2f", |x| log_errno(
    f64::from(x)
));
unary!(log10f, host_log10f, f32, log10, "log10f", |x| log_errno(
    f64::from(x)
));

macro_rules! remainder {
    ($guest:ident, $host:ident, $kind:ty, $c_name:literal) => {
        extern "win64" fn $guest(x: $kind, y: $kind) -> $kind {
            if !x.is_nan() && !y.is_nan() && (x.is_infinite() || y == 0.0) {
                native_crt::set_errno(EDOM);
            }
            #[cfg_attr(target_os = "linux", link(name = "m"))]
            extern "C" {
                #[link_name = $c_name]
                fn $host(x: $kind, y: $kind) -> $kind;
            }
            unsafe { $host(x, y) }
        }
    };
}

remainder!(fmod, host_fmod, f64, "fmod");
remainder!(fmodf, host_fmodf, f32, "fmodf");
remainder!(remainderf, host_remainderf, f32, "remainderf");

extern "win64" fn erff(x: f32) -> f32 {
    #[cfg_attr(target_os = "linux", link(name = "m"))]
    extern "C" {
        #[link_name = "erff"]
        fn host_erff(x: f32) -> f32;
    }
    unsafe { host_erff(x) }
}

macro_rules! atan2 {
    ($guest:ident, $host:ident, $kind:ty, $c_name:literal) => {
        extern "win64" fn $guest(y: $kind, x: $kind) -> $kind {
            #[cfg(target_os = "linux")]
            {
                #[link(name = "m")]
                extern "C" {
                    #[link_name = $c_name]
                    fn $host(y: $kind, x: $kind) -> $kind;
                }
                unsafe { $host(y, x) }
            }
            #[cfg(windows)]
            {
                y.atan2(x)
            }
        }
    };
}

atan2!(atan2, host_atan2, f64, "atan2");
atan2!(atan2f, host_atan2f, f32, "atan2f");

extern "win64" fn copysign(value: f64, sign: f64) -> f64 {
    value.copysign(sign)
}

extern "win64" fn copysignf(value: f32, sign: f32) -> f32 {
    value.copysign(sign)
}

// The Win64 ABI has a scalar XMM argument followed by an integer-class
// output pointer in RDX. Use the host C ABI for the library implementation.
macro_rules! decompose {
    ($guest:ident, $host:ident, $float:ty, $output:ty, $symbol:literal) => {
        unsafe extern "win64" fn $guest(value: $float, out: *mut $output) -> $float {
            #[cfg_attr(target_os = "linux", link(name = "m"))]
            extern "C" {
                #[link_name = $symbol]
                fn $host(value: $float, out: *mut $output) -> $float;
            }
            unsafe { $host(value, out) }
        }
    };
}

decompose!(modf, host_modf, f64, f64, "modf");
decompose!(modff, host_modff, f32, f32, "modff");
decompose!(frexp, host_frexp, f64, i32, "frexp");

extern "win64" fn isnan(value: f64) -> i32 {
    i32::from(value.is_nan())
}

pub fn address(id: u32) -> usize {
    match id {
        41 => floor as extern "win64" fn(f64) -> f64 as usize,
        42 => floorf as extern "win64" fn(f32) -> f32 as usize,
        43 => ceil as extern "win64" fn(f64) -> f64 as usize,
        44 => ceilf as extern "win64" fn(f32) -> f32 as usize,
        45 => trunc as extern "win64" fn(f64) -> f64 as usize,
        46 => truncf as extern "win64" fn(f32) -> f32 as usize,
        47 => round as extern "win64" fn(f64) -> f64 as usize,
        48 => roundf as extern "win64" fn(f32) -> f32 as usize,
        49 => abs as extern "win64" fn(f64) -> f64 as usize,
        50 => fabsf as extern "win64" fn(f32) -> f32 as usize,
        51 => copysign as extern "win64" fn(f64, f64) -> f64 as usize,
        52 => copysignf as extern "win64" fn(f32, f32) -> f32 as usize,
        53 => sqrt as extern "win64" fn(f64) -> f64 as usize,
        54 => sqrtf as extern "win64" fn(f32) -> f32 as usize,
        128 => acos as extern "win64" fn(f64) -> f64 as usize,
        129 => acosf as extern "win64" fn(f32) -> f32 as usize,
        130 => asin as extern "win64" fn(f64) -> f64 as usize,
        131 => asinf as extern "win64" fn(f32) -> f32 as usize,
        132 => atan as extern "win64" fn(f64) -> f64 as usize,
        133 => atanf as extern "win64" fn(f32) -> f32 as usize,
        134 => cbrtf as extern "win64" fn(f32) -> f32 as usize,
        135 => cos as extern "win64" fn(f64) -> f64 as usize,
        136 => cosf as extern "win64" fn(f32) -> f32 as usize,
        137 => sin as extern "win64" fn(f64) -> f64 as usize,
        138 => sinf as extern "win64" fn(f32) -> f32 as usize,
        139 => tan as extern "win64" fn(f64) -> f64 as usize,
        140 => tanf as extern "win64" fn(f32) -> f32 as usize,
        141 => atan2 as extern "win64" fn(f64, f64) -> f64 as usize,
        142 => atan2f as extern "win64" fn(f32, f32) -> f32 as usize,
        143 => log as extern "win64" fn(f64) -> f64 as usize,
        144 => logf as extern "win64" fn(f32) -> f32 as usize,
        145 => log2 as extern "win64" fn(f64) -> f64 as usize,
        146 => log2f as extern "win64" fn(f32) -> f32 as usize,
        147 => log10f as extern "win64" fn(f32) -> f32 as usize,
        148 => fmod as extern "win64" fn(f64, f64) -> f64 as usize,
        149 => fmodf as extern "win64" fn(f32, f32) -> f32 as usize,
        150 => remainderf as extern "win64" fn(f32, f32) -> f32 as usize,
        151 => erff as extern "win64" fn(f32) -> f32 as usize,
        183 => modf as *const () as usize,
        184 => modff as *const () as usize,
        185 => frexp as *const () as usize,
        186 => isnan as *const () as usize,
        _ => 0,
    }
}
