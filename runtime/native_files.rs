//! Win64 file API thunks for an explicitly scoped host dispatch.
use std::cell::Cell;

pub type FileDispatch = extern "C" fn(u32, *const u64, usize, *mut u32) -> u64;

const INVALID_HANDLE: u64 = u64::MAX;
const UNCHANGED_ERROR: u32 = u32::MAX;

thread_local! {
    static DISPATCH: Cell<Option<FileDispatch>> = const { Cell::new(None) };
}

struct Restore(Option<FileDispatch>);

impl Drop for Restore {
    fn drop(&mut self) {
        DISPATCH.with(|slot| slot.set(self.0));
    }
}

pub fn with_dispatch<T>(callback: Option<FileDispatch>, run: impl FnOnce() -> T) -> T {
    let _restore = Restore(DISPATCH.with(|slot| slot.replace(callback)));
    run()
}

fn invoke(operation: u32, args: &[u64], failure: u64) -> u64 {
    let Some(dispatch) = DISPATCH.with(Cell::get) else {
        super::native_win32::set_last_error(50);
        return failure;
    };
    let mut error = UNCHANGED_ERROR;
    let value = dispatch(operation, args.as_ptr(), args.len(), &mut error);
    if error != UNCHANGED_ERROR {
        super::native_win32::set_last_error(error);
    }
    value
}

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

pub fn address(id: u32) -> usize {
    match id {
        7 => create as extern "win64" fn(usize, u32, u32, usize, u32, u32, usize) -> usize as usize,
        8 => read as extern "win64" fn(usize, usize, u32, usize, usize) -> i32 as usize,
        9 => size as extern "win64" fn(usize, usize) -> i32 as usize,
        10 => seek as extern "win64" fn(usize, i64, usize, u32) -> i32 as usize,
        11 => close as extern "win64" fn(usize) -> i32 as usize,
        _ => 0,
    }
}
