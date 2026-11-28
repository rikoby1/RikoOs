//! Native calls for already-mapped PE modules.
use super::native_host;

extern "win64" fn get_module_handle_a(name: usize) -> usize {
    native_host::invoke(38, &[name as u64], 0) as usize
}

extern "win64" fn get_module_handle_w(name: usize) -> usize {
    native_host::invoke(39, &[name as u64], 0) as usize
}

extern "win64" fn get_proc_address(module: usize, name_or_ordinal: usize) -> usize {
    native_host::invoke(40, &[module as u64, name_or_ordinal as u64], 0) as usize
}

pub fn address(id: u32) -> usize {
    match id {
        38 => get_module_handle_a as extern "win64" fn(usize) -> usize as usize,
        39 => get_module_handle_w as extern "win64" fn(usize) -> usize as usize,
        40 => get_proc_address as extern "win64" fn(usize, usize) -> usize as usize,
        _ => 0,
    }
}
