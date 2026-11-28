//! Native ABI subset for known, independently implemented Win32 imports.
use std::cell::Cell;
use std::sync::OnceLock;
use std::time::Instant;

thread_local! {
    static LAST_ERROR: Cell<u32> = const { Cell::new(0) };
    static WRITABLE: Cell<Option<(usize, usize)>> = const { Cell::new(None) };
}

struct Restore(Option<(usize, usize)>);

impl Drop for Restore {
    fn drop(&mut self) {
        WRITABLE.with(|range| range.set(self.0));
    }
}

pub fn with_writable<T>(begin: usize, end: usize, run: impl FnOnce() -> T) -> T {
    let _restore = Restore(WRITABLE.with(|range| range.replace(Some((begin, end)))));
    run()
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

pub(crate) extern "win64" fn set_last_error(value: u32) {
    LAST_ERROR.with(|error| error.set(value));
}

fn write_integer(out: usize, value: i64) -> i32 {
    let allowed =
        WRITABLE.with(
            |range| match (range.get(), out.checked_add(std::mem::size_of::<i64>())) {
                (Some((begin, end)), Some(last)) => out >= begin && last <= end,
                _ => false,
            },
        );
    if !allowed {
        set_last_error(998); // ERROR_NOACCESS
        return 0;
    }
    // The entry wrapper supplies a writable guest mapping for this call scope.
    unsafe {
        std::ptr::write_unaligned(out as *mut i64, value);
    }
    1
}

extern "win64" fn performance_frequency(out: usize) -> i32 {
    write_integer(out, 1_000_000_000)
}

extern "win64" fn performance_counter(out: usize) -> i32 {
    static EPOCH: OnceLock<Instant> = OnceLock::new();
    let value = EPOCH
        .get_or_init(Instant::now)
        .elapsed()
        .as_nanos()
        .min(i64::MAX as u128) as i64;
    write_integer(out, value)
}

pub fn address(id: u32) -> usize {
    match id {
        1 => process_id as extern "win64" fn() -> u32 as usize,
        2 => thread_id as extern "win64" fn() -> u32 as usize,
        3 => get_last_error as extern "win64" fn() -> u32 as usize,
        4 => set_last_error as extern "win64" fn(u32) as usize,
        5 => performance_frequency as extern "win64" fn(usize) -> i32 as usize,
        6 => performance_counter as extern "win64" fn(usize) -> i32 as usize,
        _ => 0,
    }
}

pub fn probe() -> u32 {
    let mut output = [0i64; 3];
    let begin = output.as_mut_ptr() as usize;
    let end = begin + std::mem::size_of_val(&output);
    let old_error = get_last_error();
    set_last_error(211);
    let thread_error = std::thread::spawn(|| {
        let first = get_last_error();
        set_last_error(18);
        (first, get_last_error(), thread_id())
    })
    .join();
    let current_error = get_last_error();
    let timestamps = with_writable(begin, end, || {
        performance_frequency(begin) == 1
            && performance_counter(begin + 8) == 1
            && performance_counter(begin + 16) == 1
            && performance_counter(end - 4) == 0
            && get_last_error() == 998
    });
    let denied_after_scope = performance_frequency(begin) == 0;
    set_last_error(old_error);
    if !matches!(thread_error, Ok((0, 18, id)) if id != 0 && id != thread_id())
        || current_error != 211
        || !timestamps
        || !denied_after_scope
        || output[0] != 1_000_000_000
        || output[2] < output[1]
    {
        return 0;
    }
    1
}
