//! Native ABI subset for known, independently implemented Win32 imports.
use std::cell::Cell;
use std::sync::OnceLock;
use std::time::Instant;

thread_local! {
    static LAST_ERROR: Cell<u32> = const { Cell::new(0) };
}

extern "win64" fn process_id() -> u32 {
    std::process::id()
}

#[cfg(target_os = "linux")]
extern "win64" fn thread_id() -> u32 {
    extern "C" {
        fn gettid() -> i32;
    }
    // glibc's gettid has no arguments and does not retain guest state.
    unsafe { gettid() as u32 }
}

#[cfg(windows)]
extern "win64" fn thread_id() -> u32 {
    #[link(name = "kernel32")]
    extern "system" {
        fn GetCurrentThreadId() -> u32;
    }
    unsafe { GetCurrentThreadId() }
}

extern "win64" fn get_last_error() -> u32 {
    LAST_ERROR.with(Cell::get)
}

extern "win64" fn set_last_error(value: u32) {
    LAST_ERROR.with(|error| error.set(value));
}

extern "win64" fn performance_frequency(out: Option<&mut i64>) -> i32 {
    if let Some(out) = out {
        *out = 1_000_000_000;
        1
    } else {
        0
    }
}

extern "win64" fn performance_counter(out: Option<&mut i64>) -> i32 {
    static EPOCH: OnceLock<Instant> = OnceLock::new();
    if let Some(out) = out {
        *out = EPOCH
            .get_or_init(Instant::now)
            .elapsed()
            .as_nanos()
            .min(i64::MAX as u128) as i64;
        1
    } else {
        0
    }
}

pub fn address(id: u32) -> usize {
    match id {
        1 => process_id as extern "win64" fn() -> u32 as usize,
        2 => thread_id as extern "win64" fn() -> u32 as usize,
        3 => get_last_error as extern "win64" fn() -> u32 as usize,
        4 => set_last_error as extern "win64" fn(u32) as usize,
        5 => performance_frequency as extern "win64" fn(Option<&mut i64>) -> i32 as usize,
        6 => performance_counter as extern "win64" fn(Option<&mut i64>) -> i32 as usize,
        _ => 0,
    }
}

pub fn probe() -> u32 {
    let mut frequency = 0;
    let mut before = 0;
    let mut after = 0;
    let old_error = get_last_error();
    set_last_error(211);
    let thread_error = std::thread::spawn(|| {
        let first = get_last_error();
        set_last_error(18);
        (first, get_last_error(), thread_id())
    })
    .join();
    let current_error = get_last_error();
    set_last_error(old_error);
    if !matches!(thread_error, Ok((0, 18, id)) if id != 0 && id != thread_id())
        || current_error != 211
        || performance_frequency(Some(&mut frequency)) != 1
        || frequency != 1_000_000_000
        || performance_counter(None) != 0
        || performance_counter(Some(&mut before)) != 1
        || performance_counter(Some(&mut after)) != 1
        || after < before
    {
        return 0;
    }
    1
}
