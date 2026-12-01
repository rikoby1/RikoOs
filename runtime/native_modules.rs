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

extern "win64" fn module_filename_a(module: usize, result: usize, capacity: u32) -> u32 {
    native_host::invoke(213, &[module as u64, result as u64, capacity.into()], 0) as u32
}

extern "win64" fn module_filename_w(module: usize, result: usize, capacity: u32) -> u32 {
    native_host::invoke(214, &[module as u64, result as u64, capacity.into()], 0) as u32
}

extern "win64" fn load_library_a(name: usize) -> usize {
    native_host::invoke(215, &[name as u64], 0) as usize
}

extern "win64" fn load_library_w(name: usize) -> usize {
    native_host::invoke(216, &[name as u64], 0) as usize
}

extern "win64" fn load_library_ex_a(name: usize, file: usize, flags: u32) -> usize {
    native_host::invoke(217, &[name as u64, file as u64, flags.into()], 0) as usize
}

extern "win64" fn load_library_ex_w(name: usize, file: usize, flags: u32) -> usize {
    native_host::invoke(218, &[name as u64, file as u64, flags.into()], 0) as usize
}

extern "win64" fn free_library(module: usize) -> i32 {
    native_host::invoke(219, &[module as u64], 0) as i32
}

extern "win64" fn get_module_handle_ex_w(flags: u32, name_or_address: usize, result: usize) -> i32 {
    native_host::invoke(222, &[flags.into(), name_or_address as u64, result as u64], 0) as i32
}

extern "win64" fn disable_thread_library_calls(module: usize) -> i32 {
    native_host::invoke(225, &[module as u64], 0) as i32
}
pub fn address(id: u32) -> usize {
    match id {
        38 => get_module_handle_a as extern "win64" fn(usize) -> usize as usize,
        39 => get_module_handle_w as extern "win64" fn(usize) -> usize as usize,
        40 => get_proc_address as extern "win64" fn(usize, usize) -> usize as usize,
        213 => module_filename_a as *const () as usize,
        214 => module_filename_w as *const () as usize,
        215 => load_library_a as *const () as usize,
        216 => load_library_w as *const () as usize,
        217 => load_library_ex_a as *const () as usize,
        218 => load_library_ex_w as *const () as usize,
        219 => free_library as *const () as usize,
        222 => get_module_handle_ex_w as *const () as usize,
        225 => disable_thread_library_calls as *const () as usize,
        _ => 0,
    }
}
