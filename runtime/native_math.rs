//! Win64 CRT floating-point entry points backed by host math.
use super::native_crt;

macro_rules! unary {
    ($guest:ident, $host:ident, $kind:ty, $method:ident, $c_name:literal, $domain:expr) => {
        extern "win64" fn $guest(value: $kind) -> $kind {
            if $domain && value < 0.0 {
                native_crt::set_errno(33); // EDOM in the guest CRT.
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

unary!(floor, host_floor, f64, floor, "floor", false);
unary!(floorf, host_floorf, f32, floor, "floorf", false);
unary!(ceil, host_ceil, f64, ceil, "ceil", false);
unary!(ceilf, host_ceilf, f32, ceil, "ceilf", false);
unary!(trunc, host_trunc, f64, trunc, "trunc", false);
unary!(truncf, host_truncf, f32, trunc, "truncf", false);
unary!(round, host_round, f64, round, "round", false);
unary!(roundf, host_roundf, f32, round, "roundf", false);
unary!(abs, host_fabs, f64, abs, "fabs", false);
unary!(fabsf, host_fabsf, f32, abs, "fabsf", false);
unary!(sqrt, host_sqrt, f64, sqrt, "sqrt", true);
unary!(sqrtf, host_sqrtf, f32, sqrt, "sqrtf", true);

extern "win64" fn copysign(value: f64, sign: f64) -> f64 {
    value.copysign(sign)
}

extern "win64" fn copysignf(value: f32, sign: f32) -> f32 {
    value.copysign(sign)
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
        _ => 0,
    }
}
