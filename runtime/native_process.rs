//! Explicit narrow process parameters for the PE startup context.
use std::cell::Cell;
use std::ffi::CString;
use std::ptr;

use super::{native_crt, native_win32};

const EINVAL: i32 = 22;
const MAX_PARAMETER_BYTES: usize = 32768;

#[repr(C)]
pub struct ProcessInput {
    pub argv: *const u8,
    pub argv_bytes: usize,
    pub environment: *const u8,
    pub environment_bytes: usize,
    pub command_line: *const u8,
    pub command_line_bytes: usize,
}

struct Process {
    _arguments: Vec<CString>,
    _environment: Vec<CString>,
    argv: Vec<usize>,
    environment: Vec<usize>,
    command_line: CString,
    argc_value: Cell<i32>,
    argv_value: Cell<usize>,
    environment_ready: Cell<bool>,
}

thread_local! {
    static ACTIVE: Cell<*const Process> = const { Cell::new(ptr::null()) };
}

struct Restore(*const Process);
impl Drop for Restore {
    fn drop(&mut self) {
        ACTIVE.with(|active| active.set(self.0));
    }
}

unsafe fn checked_bytes<'a>(address: *const u8, size: usize) -> Option<&'a [u8]> {
    if size > MAX_PARAMETER_BYTES || address.is_null() {
        return None;
    }
    let bytes = unsafe { std::slice::from_raw_parts(address, size) };
    bytes.is_ascii().then_some(bytes)
}

fn strings(bytes: &[u8]) -> Option<Vec<CString>> {
    if bytes.is_empty() {
        return Some(Vec::new());
    }
    bytes
        .strip_suffix(&[0])?
        .split(|&byte| byte == 0)
        .map(|entry| CString::new(entry).ok())
        .collect()
}

/// Each input range must stay readable through this call.
pub unsafe fn with_parameters(input: &ProcessInput, run: impl FnOnce() -> u32) -> u32 {
    let prepare = || -> Option<Process> {
        let arguments = strings(unsafe { checked_bytes(input.argv, input.argv_bytes)? })?;
        let environment =
            strings(unsafe { checked_bytes(input.environment, input.environment_bytes)? })?;
        if arguments.first()?.as_bytes().is_empty()
            || environment.iter().any(|entry| {
                !entry
                    .as_bytes()
                    .iter()
                    .position(|&byte| byte == b'=')
                    .is_some_and(|position| position > 0)
            })
        {
            return None;
        }
        let command_line =
            CString::new(unsafe { checked_bytes(input.command_line, input.command_line_bytes)? })
                .ok()?;
        if command_line.as_bytes().is_empty() {
            return None;
        }
        let pointers = |values: &[CString]| {
            values
                .iter()
                .map(|value| value.as_ptr() as usize)
                .chain([0])
                .collect()
        };
        Some(Process {
            argv: pointers(&arguments),
            environment: pointers(&environment),
            _arguments: arguments,
            _environment: environment,
            command_line,
            argc_value: Cell::new(0),
            argv_value: Cell::new(0),
            environment_ready: Cell::new(false),
        })
    };
    let Some(process) = prepare() else {
        return 0x8007_0057;
    };
    let _restore = Restore(ACTIVE.with(|active| active.replace(ptr::from_ref(&process))));
    run()
}

fn get<T>(fallback: T, read: impl FnOnce(&Process) -> T) -> T {
    let active = ACTIVE.with(Cell::get);
    if active.is_null() {
        native_crt::set_errno(EINVAL);
        return fallback;
    }
    read(unsafe { &*active })
}

extern "win64" fn command_line() -> usize {
    get(0, |process| process.command_line.as_ptr() as usize)
}

extern "win64" fn winmain_command_line() -> usize {
    get(0, |process| {
        let bytes = process.command_line.as_bytes();
        // The basename token can contain whitespace inside quoted segments.
        let mut quoted = false;
        let token_end = bytes.iter().position(|&byte| {
            if byte == b'"' {
                quoted = !quoted;
            }
            byte <= b' ' && !quoted
        }).unwrap_or(bytes.len());
        let tail = bytes[token_end..].iter().position(|&byte| byte > b' ')
            .map_or(bytes.len(), |offset| token_end + offset);
        process.command_line.as_ptr().wrapping_add(tail) as usize
    })
}

extern "win64" fn configure_argv(mode: i32) -> i32 {
    get(EINVAL, |process| match mode {
        0 => {
            process.argc_value.set(0);
            process.argv_value.set(0);
            0
        }
        1 => {
            process.argc_value.set((process.argv.len() - 1) as i32);
            process.argv_value.set(process.argv.as_ptr() as usize);
            0
        }
        _ => {
            native_crt::set_errno(EINVAL);
            EINVAL
        }
    })
}

extern "win64" fn argc() -> usize {
    get(0, |process| process.argc_value.as_ptr() as usize)
}

extern "win64" fn argv() -> usize {
    get(0, |process| process.argv_value.as_ptr() as usize)
}

extern "win64" fn initialize_environment() -> i32 {
    get(EINVAL, |process| {
        process.environment_ready.set(true);
        0
    })
}

extern "win64" fn initial_environment() -> usize {
    get(0, |process| {
        if process.environment_ready.get() {
            process.environment.as_ptr() as usize
        } else {
            0
        }
    })
}

extern "win64" fn get_errno(out: usize) -> i32 {
    if !native_win32::writable(out, 4) {
        native_crt::set_errno(EINVAL);
        return EINVAL;
    }
    unsafe { ptr::write_unaligned(out as *mut i32, native_crt::errno_value()) };
    0
}

pub fn address(id: u32) -> usize {
    match id {
        57 => command_line as extern "win64" fn() -> usize as usize,
        58 => configure_argv as extern "win64" fn(i32) -> i32 as usize,
        59 => argc as extern "win64" fn() -> usize as usize,
        60 => argv as extern "win64" fn() -> usize as usize,
        61 => initialize_environment as extern "win64" fn() -> i32 as usize,
        62 => initial_environment as extern "win64" fn() -> usize as usize,
        171 => winmain_command_line as extern "win64" fn() -> usize as usize,
        63 => get_errno as extern "win64" fn(usize) -> i32 as usize,
        _ => 0,
    }
}
