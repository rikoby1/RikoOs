//! Native ABI subset for known, independently implemented Win32 imports.
use std::cell::Cell;
use std::hash::{BuildHasher, RandomState};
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

extern "win64" fn current_process() -> usize {
    usize::MAX
}

extern "win64" fn process_id() -> u32 {
    std::process::id()
}

extern "win64" fn current_thread() -> usize {
    usize::MAX - 1 // Win32 current-thread pseudo-handle.
}

fn pointer_cookie() -> usize {
    static COOKIE: OnceLock<usize> = OnceLock::new();
    *COOKIE.get_or_init(|| {
        let seed = RandomState::new().hash_one(std::process::id()) as usize;
        seed | 1
    })
}

extern "win64" fn encode_pointer(pointer: usize) -> usize {
    let cookie = pointer_cookie();
    (pointer ^ cookie).rotate_right(cookie as u32)
}

extern "win64" fn decode_pointer(pointer: usize) -> usize {
    let cookie = pointer_cookie();
    pointer.rotate_left(cookie as u32) ^ cookie
}

extern "win64" fn get_process_id(handle: usize) -> u32 {
    if handle == current_process() {
        process_id()
    } else {
        set_last_error(6); // The guest currently owns only its process pseudo-handle.
        0
    }
}

extern "win64" fn processor_feature(feature: u32) -> i32 {
    use std::is_x86_feature_detected as supports;
    #[allow(unused_unsafe)]
    let leaf1 = unsafe { std::arch::x86_64::__cpuid(1) };
    let present = match feature {
        6 => supports!("sse"),
        8 => leaf1.edx & (1 << 4) != 0,
        10 => supports!("sse2"),
        13 => supports!("sse3"),
        14 => supports!("cmpxchg16b"),
        17 => supports!("xsave") && leaf1.ecx & (1 << 27) != 0,
        36 => supports!("ssse3"),
        37 => supports!("sse4.1"),
        38 => supports!("sse4.2"),
        39 => supports!("avx"),
        40 => supports!("avx2"),
        41 => supports!("avx512f"),
        60 => supports!("bmi2"),
        _ => false,
    };
    i32::from(present)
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

pub fn writable(out: usize, size: usize) -> bool {
    let Some(last) = out.checked_add(size) else {
        return false;
    };
    WRITABLE.with(|range| {
        range
            .get()
            .is_some_and(|(begin, end)| out >= begin && last <= end)
    }) || super::native_thread::heap_contains(out, last)
        || super::native_vmem::writable(out, size)
}

fn write_integer(out: usize, value: u64) -> i32 {
    if !writable(out, 8) {
        set_last_error(998); // ERROR_NOACCESS
        return 0;
    }
    // The entry wrapper registers a writable guest mapping or an active heap allocation.
    unsafe {
        std::ptr::write_unaligned(out as *mut u64, value);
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
        .min(i64::MAX as u128) as u64;
    write_integer(out, value)
}

#[cfg(windows)]
#[link(name = "kernel32")]
extern "system" {
    fn GetTickCount64() -> u64;
    fn GetSystemTimeAsFileTime(out: *mut u64);
    fn GetSystemTimePreciseAsFileTime(out: *mut u64);
}

#[cfg(windows)]
extern "win64" fn ticks_since_boot() -> u64 {
    unsafe { GetTickCount64() }
}

#[cfg(target_os = "linux")]
extern "win64" fn ticks_since_boot() -> u64 {
    const CLOCK_BOOTTIME: i32 = 7;
    #[repr(C)]
    struct Timespec {
        seconds: i64,
        nanoseconds: i64,
    }
    extern "C" {
        fn clock_gettime(clock_id: i32, time: *mut Timespec) -> i32;
    }
    let mut time = Timespec {
        seconds: 0,
        nanoseconds: 0,
    };
    if unsafe { clock_gettime(CLOCK_BOOTTIME, &mut time) } != 0 {
        set_last_error(31); // ERROR_GEN_FAILURE
        return 0;
    }
    (time.seconds as u64).saturating_mul(1000) + time.nanoseconds as u64 / 1_000_000
}

#[cfg(windows)]
fn filetime(precise: bool) -> Option<u64> {
    let mut value = 0;
    unsafe {
        if precise {
            GetSystemTimePreciseAsFileTime(&mut value);
        } else {
            GetSystemTimeAsFileTime(&mut value);
        }
    }
    Some(value)
}

#[cfg(target_os = "linux")]
fn filetime(_precise: bool) -> Option<u64> {
    use std::time::{SystemTime, UNIX_EPOCH};
    let now = SystemTime::now();
    let unix_ticks = match now.duration_since(UNIX_EPOCH) {
        Ok(after) => (after.as_nanos() / 100) as i128,
        Err(before) => -((before.duration().as_nanos() / 100) as i128),
    };
    u64::try_from(116_444_736_000_000_000 + unix_ticks).ok()
}

fn store_filetime(out: usize, precise: bool) {
    if let Some(value) = filetime(precise) {
        write_integer(out, value);
    } else {
        set_last_error(87);
    }
}

extern "win64" fn system_time(out: usize) {
    store_filetime(out, false);
}

extern "win64" fn precise_system_time(out: usize) {
    store_filetime(out, true);
}

#[repr(C)]
struct WinSystemTime {
    year: u16,
    month: u16,
    day_of_week: u16,
    day: u16,
    hour: u16,
    minute: u16,
    second: u16,
    milliseconds: u16,
}

#[cfg(windows)]
fn utc_now() -> Option<WinSystemTime> {
    #[link(name = "kernel32")]
    extern "system" {
        fn GetSystemTime(out: *mut WinSystemTime);
    }
    let mut result = std::mem::MaybeUninit::uninit();
    unsafe {
        GetSystemTime(result.as_mut_ptr());
        Some(result.assume_init())
    }
}

#[cfg(target_os = "linux")]
fn utc_now() -> Option<WinSystemTime> {
    use std::ffi::{c_char, c_long};
    use std::mem::MaybeUninit;
    use std::time::{SystemTime, UNIX_EPOCH};

    #[repr(C)]
    struct Tm {
        second: i32,
        minute: i32,
        hour: i32,
        day: i32,
        month: i32,
        year: i32,
        day_of_week: i32,
        year_day: i32,
        daylight_saving: i32,
        utc_offset: c_long,
        zone: *const c_char,
    }

    extern "C" {
        fn gmtime_r(seconds: *const i64, result: *mut Tm) -> *mut Tm;
    }

    let now = SystemTime::now();
    let millis = match now.duration_since(UNIX_EPOCH) {
        Ok(after) => after.as_millis() as i128,
        Err(before) => -(before.duration().as_nanos().div_ceil(1_000_000) as i128),
    };
    let seconds = i64::try_from(millis.div_euclid(1000)).ok()?;
    let mut tm = MaybeUninit::uninit();
    if unsafe { gmtime_r(&seconds, tm.as_mut_ptr()) }.is_null() {
        return None;
    }
    let tm = unsafe { tm.assume_init() };
    Some(WinSystemTime {
        year: u16::try_from(tm.year.checked_add(1900)?).ok()?,
        month: (tm.month + 1) as u16,
        day_of_week: tm.day_of_week as u16,
        day: tm.day as u16,
        hour: tm.hour as u16,
        minute: tm.minute as u16,
        second: tm.second as u16,
        milliseconds: millis.rem_euclid(1000) as u16,
    })
}

extern "win64" fn get_system_time(out: usize) {
    if !writable(out, std::mem::size_of::<WinSystemTime>()) {
        set_last_error(998);
        return;
    }
    if let Some(value) = utc_now() {
        unsafe { std::ptr::write_unaligned(out as *mut WinSystemTime, value) };
    } else {
        set_last_error(31);
    }
}

extern "win64" fn sleep(milliseconds: u32) {
    match milliseconds {
        0 => std::thread::yield_now(),
        u32::MAX => loop {
            std::thread::park();
        },
        _ => std::thread::sleep(std::time::Duration::from_millis(milliseconds.into())),
    }
}

pub fn address(id: u32) -> usize {
    match id {
        1 => process_id as extern "win64" fn() -> u32 as usize,
        2 => thread_id as extern "win64" fn() -> u32 as usize,
        3 => get_last_error as extern "win64" fn() -> u32 as usize,
        4 => set_last_error as extern "win64" fn(u32) as usize,
        5 => performance_frequency as extern "win64" fn(usize) -> i32 as usize,
        6 => performance_counter as extern "win64" fn(usize) -> i32 as usize,
        19 => ticks_since_boot as extern "win64" fn() -> u64 as usize,
        20 => system_time as extern "win64" fn(usize) as usize,
        21 => precise_system_time as extern "win64" fn(usize) as usize,
        29 => current_process as extern "win64" fn() -> usize as usize,
        55 => sleep as extern "win64" fn(u32) as usize,
        56 => get_system_time as extern "win64" fn(usize) as usize,
        120 => current_thread as extern "win64" fn() -> usize as usize,
        121 => get_process_id as extern "win64" fn(usize) -> u32 as usize,
        122 => processor_feature as extern "win64" fn(u32) -> i32 as usize,
        123 => encode_pointer as extern "win64" fn(usize) -> usize as usize,
        124 => decode_pointer as extern "win64" fn(usize) -> usize as usize,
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
