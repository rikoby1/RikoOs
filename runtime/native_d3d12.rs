//! Win64 COM thunks for the application D3D12 profile.
use super::native_host::invoke;

const E_NOTIMPL: u64 = 0x8000_4001;

pub extern "win64" fn create_device(adapter: usize, level: u32, iid: usize, out: usize) -> i32 {
    invoke(240, &[adapter as u64, level.into(), iid as u64, out as u64], E_NOTIMPL) as i32
}

extern "win64" fn query(this: usize, iid: usize, out: usize) -> i32 {
    invoke(241, &[this as u64, iid as u64, out as u64], E_NOTIMPL) as i32
}

extern "win64" fn add_ref(this: usize) -> u32 { invoke(242, &[this as u64], 0) as u32 }
extern "win64" fn release(this: usize) -> u32 { invoke(243, &[this as u64], 0) as u32 }
extern "win64" fn nodes(this: usize) -> u32 { invoke(244, &[this as u64], 0) as u32 }

extern "win64" fn create_queue(this: usize, desc: usize, iid: usize, out: usize) -> i32 {
    invoke(245, &[this as u64, desc as u64, iid as u64, out as u64], E_NOTIMPL) as i32
}

extern "win64" fn create_resource(this: usize, heap: usize, flags: u32, desc: usize, state: u32,
                                 clear: usize, iid: usize, out: usize) -> i32 {
    invoke(246, &[this as u64, heap as u64, flags.into(), desc as u64, state.into(),
                  clear as u64, iid as u64, out as u64], E_NOTIMPL) as i32
}

extern "win64" fn map(this: usize, subresource: u32, range: usize, out: usize) -> i32 {
    invoke(247, &[this as u64, subresource.into(), range as u64, out as u64], E_NOTIMPL) as i32
}

extern "win64" fn unmap(this: usize, subresource: u32, range: usize) {
    invoke(248, &[this as u64, subresource.into(), range as u64], 0);
}

extern "win64" fn descriptor(this: usize, out: usize) -> usize {
    invoke(249, &[this as u64, out as u64], 0) as usize
}

extern "win64" fn device(this: usize, iid: usize, out: usize) -> i32 {
    invoke(250, &[this as u64, iid as u64, out as u64], E_NOTIMPL) as i32
}

extern "win64" fn heap(this: usize, properties: usize, flags: usize) -> i32 {
    invoke(251, &[this as u64, properties as u64, flags as u64], E_NOTIMPL) as i32
}

extern "win64" fn unsupported<const SLOT: u64>(this: usize) -> usize {
    invoke(252, &[this as u64, SLOT], E_NOTIMPL) as usize
}

macro_rules! call {
    ($name:ident, $id:literal, ($($arg:ident: $ty:ty),*), $result:ty, $fallback:expr) => {
        extern "win64" fn $name($($arg: $ty),*) -> $result {
            invoke($id, &[$($arg as u64),*], $fallback) as $result
        }
    };
}
call!(create_allocator, 253, (this: usize, kind: u32, iid: usize, out: usize), i32, E_NOTIMPL);
call!(create_list, 254, (this: usize, node: u32, kind: u32, allocator: usize, pso: usize, iid: usize, out: usize), i32, E_NOTIMPL);
call!(close_list, 255, (this: usize), i32, E_NOTIMPL);
call!(reset_list, 256, (this: usize, allocator: usize, pso: usize), i32, E_NOTIMPL);
call!(copy_buffer, 257, (this: usize, dst: usize, dst_off: u64, src: usize, src_off: u64, size: u64), i32, E_NOTIMPL);
call!(execute, 258, (this: usize, count: u32, lists: usize), i32, E_NOTIMPL);
call!(reset_allocator, 259, (this: usize), i32, E_NOTIMPL);
call!(create_fence, 260, (this: usize, initial: u64, flags: u32, iid: usize, out: usize), i32, E_NOTIMPL);
call!(queue_signal, 261, (this: usize, fence: usize, value: u64), i32, E_NOTIMPL);
call!(completed, 262, (this: usize), u64, u64::MAX);
call!(fence_signal, 263, (this: usize, value: u64), i32, E_NOTIMPL);
call!(fence_event, 264, (this: usize, value: u64, event: usize), i32, E_NOTIMPL);
call!(queue_wait, 265, (this: usize, fence: usize, value: u64), i32, E_NOTIMPL);
call!(removed, 266, (this: usize), i32, E_NOTIMPL);
call!(list_kind, 267, (this: usize), u32, u32::MAX as u64);
call!(create_descriptor_heap, 268, (this: usize, desc: usize, iid: usize, out: usize), i32, E_NOTIMPL);
call!(descriptor_increment, 269, (this: usize, kind: u32), u32, 0);
call!(cpu_descriptor, 270, (this: usize, out: usize), usize, 0);
call!(create_rtv, 271, (this: usize, resource: usize, desc: usize, handle: usize), i32, E_NOTIMPL);
call!(clear_rtv, 272, (this: usize, handle: usize, color: usize, count: u32, rects: usize), i32, E_NOTIMPL);
call!(resource_barrier, 273, (this: usize, count: u32, barriers: usize), i32, E_NOTIMPL);
call!(copy_texture, 274, (this: usize, dst: usize, x: u32, y: u32, z: u32, src: usize, region: usize), i32, E_NOTIMPL);
call!(swapchain, 301, (this: usize, queue: usize, window: usize, desc: usize, fullscreen: usize, output: usize, out: usize), i32, E_NOTIMPL);
call!(present, 302, (this: usize, interval: u32, flags: u32), i32, E_NOTIMPL);
call!(back_buffer, 303, (this: usize, index: u32, iid: usize, out: usize), i32, E_NOTIMPL);
call!(back_index, 304, (this: usize), u32, u32::MAX as u64);
call!(present_count, 305, (this: usize, out: usize), i32, E_NOTIMPL);
call!(swapchain_window, 306, (this: usize, out: usize), i32, E_NOTIMPL);
call!(swapchain_desc, 307, (this: usize, out: usize), i32, E_NOTIMPL);
call!(swapchain_device, 308, (this: usize, iid: usize, out: usize), i32, E_NOTIMPL);
call!(create_root, 311, (this: usize, node: u32, blob: usize, size: usize, iid: usize, out: usize), i32, E_NOTIMPL);
call!(create_pipeline, 312, (this: usize, desc: usize, iid: usize, out: usize), i32, E_NOTIMPL);
call!(set_root, 313, (this: usize, root: usize), i32, E_NOTIMPL);
call!(set_pipeline, 314, (this: usize, pso: usize), i32, E_NOTIMPL);
call!(set_constants, 315, (this: usize, index: u32, count: u32, values: usize, offset: u32), i32, E_NOTIMPL);
call!(set_targets, 316, (this: usize, count: u32, handles: usize, range: i32, depth: usize), i32, E_NOTIMPL);
call!(set_topology, 317, (this: usize, topology: u32), i32, E_NOTIMPL);
call!(set_viewport, 318, (this: usize, count: u32, data: usize), i32, E_NOTIMPL);
call!(set_scissor, 319, (this: usize, count: u32, data: usize), i32, E_NOTIMPL);
call!(draw_instanced, 320, (this: usize, vertices: u32, instances: u32, first: u32, instance: u32), i32, E_NOTIMPL);
call!(gpu_descriptor, 321, (this: usize, out: usize), usize, 0);
call!(set_descriptor_heaps, 322, (this: usize, count: u32, heaps: usize), i32, E_NOTIMPL);
call!(create_srv, 323, (this: usize, resource: usize, desc: usize, handle: usize), i32, E_NOTIMPL);
call!(create_sampler, 324, (this: usize, desc: usize, handle: usize), i32, E_NOTIMPL);
call!(create_event, 325, (security: usize, manual: i32, initial: i32, name: usize), usize, 0);
call!(wait_event, 326, (handle: usize, milliseconds: u32), u32, u32::MAX as u64);
call!(reset_event, 327, (handle: usize), i32, 0);
call!(close_event, 328, (handle: usize), i32, 0);
call!(set_root_table, 329, (this: usize, index: u32, handle: u64), i32, E_NOTIMPL);
call!(serialize_root, 330, (desc: usize, out: usize, error: usize), i32, E_NOTIMPL);
call!(xbox_create_device, 331, (adapter: usize, parameters: usize, iid: usize, out: usize), i32, E_NOTIMPL);
call!(xbox_configure_virtual_memory, 332, (config: usize), i32, E_NOTIMPL);
call!(blob_pointer, 333, (this: usize), usize, 0);
call!(blob_size, 334, (this: usize), usize, 0);

pub(super) fn scarlett_export(operation: u32) -> usize {
    match operation {
        330 => serialize_root as *const () as usize,
        331 => xbox_create_device as *const () as usize,
        332 => xbox_configure_virtual_memory as *const () as usize,
        _ => 0,
    }
}

pub(super) extern "win64" fn dxgi_factory(flags: u32, iid: usize, out: usize) -> i32 {
    invoke(300, &[flags.into(), iid as u64, out as u64], E_NOTIMPL) as i32
}

pub(super) extern "win64" fn create_window(
    ex: u32, class: usize, title: usize, style: u32, x: i32, y: i32, width: i32, height: i32,
    parent: usize, menu: usize, instance: usize, parameter: usize,
) -> usize {
    invoke(309, &[ex.into(), class as u64, title as u64, style.into(), x as u32 as u64, y as u32 as u64,
                  width as u32 as u64, height as u32 as u64, parent as u64, menu as u64,
                  instance as u64, parameter as u64], 0) as usize
}

pub(super) extern "win64" fn destroy_window(window: usize) -> i32 {
    invoke(310, &[window as u64], 0) as i32
}

pub(super) fn event_export(operation: u32) -> usize {
    match operation {
        325 => create_event as *const () as usize,
        326 => wait_event as *const () as usize,
        327 => reset_event as *const () as usize,
        328 => close_event as *const () as usize,
        _ => 0,
    }
}

const DENIED: [extern "win64" fn(usize) -> usize; 60] = [
    unsupported::<0>, unsupported::<1>, unsupported::<2>, unsupported::<3>, unsupported::<4>,
    unsupported::<5>, unsupported::<6>, unsupported::<7>, unsupported::<8>, unsupported::<9>,
    unsupported::<10>, unsupported::<11>, unsupported::<12>, unsupported::<13>, unsupported::<14>,
    unsupported::<15>, unsupported::<16>, unsupported::<17>, unsupported::<18>, unsupported::<19>,
    unsupported::<20>, unsupported::<21>, unsupported::<22>, unsupported::<23>, unsupported::<24>,
    unsupported::<25>, unsupported::<26>, unsupported::<27>, unsupported::<28>, unsupported::<29>,
    unsupported::<30>, unsupported::<31>, unsupported::<32>, unsupported::<33>, unsupported::<34>,
    unsupported::<35>, unsupported::<36>, unsupported::<37>, unsupported::<38>, unsupported::<39>,
    unsupported::<40>, unsupported::<41>, unsupported::<42>, unsupported::<43>,
    unsupported::<44>, unsupported::<45>, unsupported::<46>, unsupported::<47>, unsupported::<48>,
    unsupported::<49>, unsupported::<50>, unsupported::<51>, unsupported::<52>, unsupported::<53>,
    unsupported::<54>, unsupported::<55>, unsupported::<56>, unsupported::<57>, unsupported::<58>,
    unsupported::<59>,
];

#[no_mangle]
pub extern "C" fn riko_d3d12_method(kind: u32, slot: usize) -> usize {
    if kind == 12 {
        return match slot {
            0..=2 | 7 | 16 => riko_d3d12_method(0, slot),
            0..=59 => DENIED[slot] as *const () as usize,
            60..=159 => unsupported::<160> as *const () as usize,
            _ => 0,
        };
    }
    let size = match kind { 0 => 44, 1 => 19, 2 => 15, 3 => 9, 4 => 60, 5 => 11, 6 => 11,
                            7 => 25, 8 => 40, 9 => 8, 10 => 9, 11 => 5, _ => return 0 };
    if slot >= size { return 0; }
    match (kind, slot) {
        (_, 0) => query as *const () as usize,
        (_, 1) => add_ref as *const () as usize,
        (_, 2) => release as *const () as usize,
        (0, 7) => nodes as *const () as usize,
        (0, 8) => create_queue as *const () as usize,
        (0, 9) => create_allocator as *const () as usize,
        (0, 10) => create_pipeline as *const () as usize,
        (0, 12) => create_list as *const () as usize,
        (0, 14) => create_descriptor_heap as *const () as usize,
        (0, 15) => descriptor_increment as *const () as usize,
        (0, 16) => create_root as *const () as usize,
        (0, 18) => create_srv as *const () as usize,
        (0, 20) => create_rtv as *const () as usize,
        (0, 22) => create_sampler as *const () as usize,
        (0, 27) => create_resource as *const () as usize,
        (0, 36) => create_fence as *const () as usize,
        (0, 37) => removed as *const () as usize,
        (1..=6 | 9 | 10, 7) => device as *const () as usize,
        (1, 10) => execute as *const () as usize,
        (1, 14) => queue_signal as *const () as usize,
        (1, 15) => queue_wait as *const () as usize,
        (1, 18) | (2, 10) => descriptor as *const () as usize,
        (2, 8) => map as *const () as usize,
        (2, 9) => unmap as *const () as usize,
        (2, 14) => heap as *const () as usize,
        (3, 8) => reset_allocator as *const () as usize,
        (4, 8) => list_kind as *const () as usize,
        (4, 9) => close_list as *const () as usize,
        (4, 10) => reset_list as *const () as usize,
        (4, 12) => draw_instanced as *const () as usize,
        (4, 15) => copy_buffer as *const () as usize,
        (4, 16) => copy_texture as *const () as usize,
        (4, 20) => set_topology as *const () as usize,
        (4, 21) => set_viewport as *const () as usize,
        (4, 22) => set_scissor as *const () as usize,
        (4, 25) => set_pipeline as *const () as usize,
        (4, 26) => resource_barrier as *const () as usize,
        (4, 28) => set_descriptor_heaps as *const () as usize,
        (4, 30) => set_root as *const () as usize,
        (4, 32) => set_root_table as *const () as usize,
        (4, 36) => set_constants as *const () as usize,
        (4, 46) => set_targets as *const () as usize,
        (4, 48) => clear_rtv as *const () as usize,
        (5, 8) => completed as *const () as usize,
        (5, 9) => fence_event as *const () as usize,
        (5, 10) => fence_signal as *const () as usize,
        (6, 8) => descriptor as *const () as usize,
        (6, 9) => cpu_descriptor as *const () as usize,
        (6, 10) => gpu_descriptor as *const () as usize,
        (7, 15) => swapchain as *const () as usize,
        (8, 7) => swapchain_device as *const () as usize,
        (8, 8) => present as *const () as usize,
        (8, 9) => back_buffer as *const () as usize,
        (8, 17) => present_count as *const () as usize,
        (8, 18) => swapchain_desc as *const () as usize,
        (8, 20) => swapchain_window as *const () as usize,
        (8, 36) => back_index as *const () as usize,
        (11, 3) => blob_pointer as *const () as usize,
        (11, 4) => blob_size as *const () as usize,
        _ => DENIED[slot] as *const () as usize,
    }
}
