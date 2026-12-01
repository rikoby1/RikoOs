//! Scoped thunk dispatch shared by file and Xbox memory calls.
use std::cell::Cell;

pub type HostCall = extern "C" fn(u32, *const u64, usize, *mut u32) -> u64;

const UNCHANGED_ERROR: u32 = u32::MAX;

thread_local! {
    static DISPATCH: Cell<Option<HostCall>> = const { Cell::new(None) };
}

struct Restore(Option<HostCall>);

impl Drop for Restore {
    fn drop(&mut self) {
        DISPATCH.with(|slot| slot.set(self.0));
    }
}

pub fn with_dispatch<T>(callback: Option<HostCall>, run: impl FnOnce() -> T) -> T {
    let _restore = Restore(DISPATCH.with(|slot| slot.replace(callback)));
    run()
}

pub(super) fn current_dispatch() -> Option<HostCall> {
    DISPATCH.with(Cell::get)
}

pub(super) extern "win64" fn application_call(op: u32, a: u64, b: u64, c: u64, d: u64) -> u64 {
    invoke(231, &[op.into(), a, b, c, d], 0x8000_4001)
}

pub fn invoke(operation: u32, args: &[u64], failure: u64) -> u64 {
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
