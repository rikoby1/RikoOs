//! Win64 Vulkan loader entry points backed by the owning application dispatcher.
use super::native_host::invoke;

const INIT_FAILED: u64 = 0xffff_fffd;

extern "win64" fn get_proc(instance: usize, name: usize) -> usize {
    invoke(232, &[instance as u64, name as u64], 0) as usize
}

extern "win64" fn version(output: usize) -> i32 {
    invoke(233, &[output as u64], INIT_FAILED) as i32
}

extern "win64" fn extensions(layer: usize, count: usize, output: usize) -> i32 {
    invoke(234, &[layer as u64, count as u64, output as u64], INIT_FAILED) as i32
}

extern "win64" fn layers(count: usize, output: usize) -> i32 {
    invoke(235, &[count as u64, output as u64], INIT_FAILED) as i32
}

extern "win64" fn create(info: usize, allocator: usize, output: usize) -> i32 {
    invoke(236, &[info as u64, allocator as u64, output as u64], INIT_FAILED) as i32
}

extern "win64" fn destroy(instance: usize, allocator: usize) {
    invoke(237, &[instance as u64, allocator as u64], 0);
}

extern "win64" fn physical_devices(instance: usize, count: usize, output: usize) -> i32 {
    invoke(238, &[instance as u64, count as u64, output as u64], INIT_FAILED) as i32
}

extern "win64" fn queue_families(physical: usize, count: usize, output: usize) {
    invoke(239, &[physical as u64, count as u64, output as u64], 0);
}

pub fn address(id: u32) -> usize {
    match id {
        232 => get_proc as *const () as usize,
        233 => version as *const () as usize,
        234 => extensions as *const () as usize,
        235 => layers as *const () as usize,
        236 => create as *const () as usize,
        237 => destroy as *const () as usize,
        238 => physical_devices as *const () as usize,
        239 => queue_families as *const () as usize,
        _ => 0,
    }
}
