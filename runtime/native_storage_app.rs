//! Win64 thunks for the application DirectStorage profile.
use super::native_host::invoke;

macro_rules! call {
    ($name:ident, $op:literal, ($($arg:ident: $ty:ty),*), $result:ty, $fallback:expr) => {
        pub(super) extern "win64" fn $name($($arg: $ty),*) -> $result {
            invoke($op, &[$($arg as u64),*], $fallback) as $result
        }
    };
}
const HRESULT: u64 = 0x8000_4001;
call!(factory, 280, (iid: usize, out: usize), u32, HRESULT);
call!(query, 281, (this: usize, iid: usize, out: usize), u32, HRESULT);
call!(add_ref, 282, (this: usize), u32, 0);
call!(release, 283, (this: usize), u32, 0);
call!(open, 284, (this: usize, path: usize, iid: usize, out: usize), u32, HRESULT);
call!(status, 285, (this: usize, count: u32, name: usize, iid: usize, out: usize), u32, HRESULT);
call!(staging, 286, (this: usize, bytes: u32), u32, HRESULT);
call!(queue, 287, (this: usize, desc: usize, iid: usize, out: usize), u32, HRESULT);
call!(close, 288, (this: usize), u32, 0);
call!(enqueue, 289, (this: usize, request: usize), u32, 0);
call!(marker, 290, (this: usize, status: usize, index: u32), u32, 0);
call!(submit, 291, (this: usize), u32, 0);
call!(cancel, 292, (this: usize, mask: u64, tag: u64), u32, 0);
call!(complete, 293, (this: usize, index: u32), u8, 0);
call!(result, 294, (this: usize, index: u32), u32, HRESULT);
call!(legacy_queue, 296, (this: usize, desc: usize, iid: usize, out: usize), u32, HRESULT);
call!(create_codec, 297, (format: u8, threads: u32, iid: usize, out: usize), u32, HRESULT);
call!(decompress, 298, (this: usize, data: usize, size: usize, target: usize, capacity: usize, written: usize), u32, HRESULT);
call!(compress, 299, (this: usize, data: usize, size: usize, setting: u32, target: usize, capacity: usize, written: usize), u32, HRESULT);

extern "win64" fn unavailable<const SLOT: u64>(this: usize) -> usize {
    invoke(295, &[this as u64, SLOT], 0) as usize
}

#[no_mangle]
pub extern "C" fn riko_storage_method(kind: u32, slot: usize) -> usize {
    let size = match kind { 0 => 11, 1 => 5, 2 => 13, 3 => 5, 4 => 6, _ => return 0 };
    if slot >= size { return 0; }
    match (kind, slot) {
        (_, 0) => query as *const () as usize,
        (_, 1) => add_ref as *const () as usize,
        (_, 2) => release as *const () as usize,
        (0, 3) => legacy_queue as *const () as usize,
        (0, 4) => open as *const () as usize,
        (0, 5) => status as *const () as usize,
        (0, 8) => staging as *const () as usize,
        (0, 10) => queue as *const () as usize,
        (1, 3) => close as *const () as usize,
        (2, 3) => enqueue as *const () as usize,
        (2, 4) => marker as *const () as usize,
        (2, 6) => submit as *const () as usize,
        (2, 7) => cancel as *const () as usize,
        (3, 3) => complete as *const () as usize,
        (3, 4) => result as *const () as usize,
        (4, 3) => compress as *const () as usize,
        (4, 4) => decompress as *const () as usize,
        (_, 3) => unavailable::<3> as *const () as usize,
        (_, 4) => unavailable::<4> as *const () as usize,
        (_, 5) => unavailable::<5> as *const () as usize,
        (_, 6) => unavailable::<6> as *const () as usize,
        (_, 7) => unavailable::<7> as *const () as usize,
        (_, 8) => unavailable::<8> as *const () as usize,
        (_, 9) => unavailable::<9> as *const () as usize,
        (_, 10) => unavailable::<10> as *const () as usize,
        (_, 11) => unavailable::<11> as *const () as usize,
        _ => unavailable::<12> as *const () as usize,
    }
}
