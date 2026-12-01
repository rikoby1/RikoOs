//! Win64 file API thunks for an explicitly scoped host dispatch.
use super::native_host::invoke;

const INVALID_HANDLE: u64 = u64::MAX;
const CREATE_FILE2_CALL: u32 = 197;

extern "win64" fn create(
    name: usize,
    access: u32,
    share: u32,
    security: usize,
    disposition: u32,
    flags: u32,
    template: usize,
) -> usize {
    invoke(
        7,
        &[
            name as u64,
            access.into(),
            share.into(),
            security as u64,
            disposition.into(),
            flags.into(),
            template as u64,
        ],
        INVALID_HANDLE,
    ) as usize
}

extern "win64" fn read(
    handle: usize,
    buffer: usize,
    count: u32,
    completed: usize,
    overlapped: usize,
) -> i32 {
    invoke(
        8,
        &[
            handle as u64,
            buffer as u64,
            count.into(),
            completed as u64,
            overlapped as u64,
        ],
        0,
    ) as i32
}

extern "win64" fn size(handle: usize, result: usize) -> i32 {
    invoke(9, &[handle as u64, result as u64], 0) as i32
}

extern "win64" fn seek(handle: usize, distance: i64, result: usize, origin: u32) -> i32 {
    invoke(
        10,
        &[handle as u64, distance as u64, result as u64, origin.into()],
        0,
    ) as i32
}

extern "win64" fn close(handle: usize) -> i32 {
    invoke(11, &[handle as u64], 0) as i32
}

extern "win64" fn create_file2(
    name: usize,
    access: u32,
    share: u32,
    disposition: u32,
    parameters: usize,
) -> usize {
    invoke(
        CREATE_FILE2_CALL,
        &[name as u64, access.into(), share.into(), disposition.into(), parameters as u64],
        INVALID_HANDLE,
    ) as usize
}

pub fn address(id: u32) -> usize {
    match id {
        7 => create as extern "win64" fn(usize, u32, u32, usize, u32, u32, usize) -> usize as usize,
        8 => read as extern "win64" fn(usize, usize, u32, usize, usize) -> i32 as usize,
        9 => size as extern "win64" fn(usize, usize) -> i32 as usize,
        10 => seek as extern "win64" fn(usize, i64, usize, u32) -> i32 as usize,
        11 => close as extern "win64" fn(usize) -> i32 as usize,
        CREATE_FILE2_CALL => create_file2 as extern "win64" fn(usize, u32, u32, u32, usize) -> usize as usize,
        _ => 0,
    }
}
