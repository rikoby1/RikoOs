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

pub(super) fn current_writable_range() -> Option<(usize, usize)> {
    WRITABLE.with(Cell::get)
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
#[derive(Clone, Copy)]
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
fn calendar_now(local: bool) -> Option<WinSystemTime> {
    #[link(name = "kernel32")]
    extern "system" {
        fn GetSystemTime(out: *mut WinSystemTime);
        fn GetLocalTime(out: *mut WinSystemTime);
    }
    let mut result = std::mem::MaybeUninit::uninit();
    unsafe {
        if local {
            GetLocalTime(result.as_mut_ptr());
        } else {
            GetSystemTime(result.as_mut_ptr());
        }
        Some(result.assume_init())
    }
}

#[cfg(target_os = "linux")]
fn calendar_now(local: bool) -> Option<WinSystemTime> {
    use std::time::{SystemTime, UNIX_EPOCH};
    let now = SystemTime::now();
    let millis = match now.duration_since(UNIX_EPOCH) {
        Ok(after) => after.as_millis() as i128,
        Err(before) => -(before.duration().as_nanos().div_ceil(1_000_000) as i128),
    };
    calendar_at(millis, local)
}

#[cfg(target_os = "linux")]
fn calendar_at(millis: i128, local: bool) -> Option<WinSystemTime> {
    use std::ffi::{c_char, c_long};
    use std::mem::MaybeUninit;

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
        fn localtime_r(seconds: *const i64, result: *mut Tm) -> *mut Tm;
    }

    let seconds = i64::try_from(millis.div_euclid(1000)).ok()?;
    let mut tm = MaybeUninit::uninit();
    let convert = if local { localtime_r } else { gmtime_r };
    if unsafe { convert(&seconds, tm.as_mut_ptr()) }.is_null() {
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

fn store_calendar_now(out: usize, local: bool) {
    if !writable(out, std::mem::size_of::<WinSystemTime>()) {
        set_last_error(998);
        return;
    }
    if let Some(value) = calendar_now(local) {
        unsafe { std::ptr::write_unaligned(out as *mut WinSystemTime, value) };
    } else {
        set_last_error(31);
    }
}

extern "win64" fn get_system_time(out: usize) {
    store_calendar_now(out, false);
}

extern "win64" fn get_local_time(out: usize) {
    store_calendar_now(out, true);
}

const EPOCH_TICKS: i128 = 116_444_736_000_000_000;
const TICKS_PER_MILLISECOND: i128 = 10_000;

fn calendar_ticks(input: WinSystemTime) -> Option<u64> {
    let year = i128::from(input.year);
    let monthly_days = [
        31,
        28 + u16::from(year % 4 == 0 && (year % 100 != 0 || year % 400 == 0)),
        31,
        30,
        31,
        30,
        31,
        31,
        30,
        31,
        30,
        31,
    ];
    let month = usize::from(input.month.checked_sub(1)?);
    let max_day = *monthly_days.get(month)?;
    if year < 1601
        || !(1..=max_day).contains(&input.day)
        || input.hour > 23
        || input.minute > 59
        || input.second > 59
        || input.milliseconds > 999
    {
        return None;
    }
    let leaps = |through| through / 4 - through / 100 + through / 400;
    let days = (year - 1601) * 365 + leaps(year - 1) - leaps(1600)
        + monthly_days[..month]
            .iter()
            .map(|&n| i128::from(n))
            .sum::<i128>()
        + i128::from(input.day - 1);
    let seconds = days * 86_400
        + i128::from(input.hour) * 3600
        + i128::from(input.minute) * 60
        + i128::from(input.second);
    let ticks = (seconds * 1000 + i128::from(input.milliseconds)) * TICKS_PER_MILLISECOND;
    (ticks <= i128::from(i64::MAX)).then_some(ticks as u64)
}

#[cfg(windows)]
fn calendar_from_ticks(ticks: u64) -> Option<WinSystemTime> {
    #[link(name = "kernel32")]
    extern "system" {
        fn FileTimeToSystemTime(input: *const u64, output: *mut WinSystemTime) -> i32;
    }
    let mut result = std::mem::MaybeUninit::uninit();
    if unsafe { FileTimeToSystemTime(&ticks, result.as_mut_ptr()) } == 0 {
        return None;
    }
    Some(unsafe { result.assume_init() })
}

#[cfg(target_os = "linux")]
fn calendar_from_ticks(ticks: u64) -> Option<WinSystemTime> {
    if ticks > i64::MAX as u64 {
        return None;
    }
    calendar_at(
        (i128::from(ticks) - EPOCH_TICKS).div_euclid(TICKS_PER_MILLISECOND),
        false,
    )
}

extern "win64" fn filetime_to_system(input: usize, output: usize) -> i32 {
    if !writable(input, 8) || !writable(output, std::mem::size_of::<WinSystemTime>()) {
        set_last_error(998);
        return 0;
    }
    let ticks = unsafe { std::ptr::read_unaligned(input as *const u64) };
    let Some(calendar) = calendar_from_ticks(ticks) else {
        set_last_error(87);
        return 0;
    };
    unsafe { std::ptr::write_unaligned(output as *mut WinSystemTime, calendar) };
    1
}

extern "win64" fn system_to_filetime(input: usize, output: usize) -> i32 {
    if !writable(input, std::mem::size_of::<WinSystemTime>()) || !writable(output, 8) {
        set_last_error(998);
        return 0;
    }
    let input = unsafe { std::ptr::read_unaligned(input as *const WinSystemTime) };
    let Some(ticks) = calendar_ticks(input) else {
        set_last_error(87);
        return 0;
    };
    write_integer(output, ticks)
}

extern "win64" fn time64(out: usize) -> i64 {
    let mut seconds = filetime(false).map_or(-1, |ticks| {
        let seconds = (i128::from(ticks) - EPOCH_TICKS).div_euclid(10_000_000);
        if (0..=32_535_215_999).contains(&seconds) {
            seconds as i64
        } else {
            -1
        }
    });
    if out != 0 && write_integer(out, seconds as u64) == 0 {
        seconds = -1;
    }
    if seconds == -1 {
        super::native_crt::set_errno(22);
    }
    seconds
}

extern "win64" fn difftime64(end: i64, start: i64) -> f64 {
    (i128::from(end) - i128::from(start)) as f64
}

#[cfg(windows)]
fn host_stack_limits() -> Option<(usize, usize)> {
    #[link(name = "kernel32")]
    extern "system" {
        fn GetCurrentThreadStackLimits(low: *mut usize, high: *mut usize);
    }
    let (mut low, mut high) = (0, 0);
    unsafe { GetCurrentThreadStackLimits(&mut low, &mut high) };
    (low < high).then_some((low, high))
}

#[cfg(all(target_os = "linux", target_env = "gnu"))]
fn host_stack_limits() -> Option<(usize, usize)> {
    // glibc's AMD64 pthread_attr_t has 56 bytes with size_t alignment.
    #[repr(C, align(8))]
    struct ThreadAttributes([u8; 56]);
    extern "C" {
        fn pthread_self() -> usize;
        fn pthread_getattr_np(thread: usize, attr: *mut ThreadAttributes) -> i32;
        fn pthread_attr_getstack(
            attr: *const ThreadAttributes,
            low: *mut usize,
            size: *mut usize,
        ) -> i32;
        fn pthread_attr_destroy(attr: *mut ThreadAttributes) -> i32;
    }
    let mut attributes = std::mem::MaybeUninit::<ThreadAttributes>::uninit();
    let attr = attributes.as_mut_ptr();
    if unsafe { pthread_getattr_np(pthread_self(), attr) } != 0 {
        return None;
    }
    let (mut low, mut length) = (0usize, 0usize);
    let result = unsafe { pthread_attr_getstack(attr, &mut low, &mut length) };
    unsafe { pthread_attr_destroy(attr) };
    if result != 0 || length == 0 {
        return None;
    }
    Some((low, low.checked_add(length)?))
}

#[cfg(all(target_os = "linux", not(target_env = "gnu")))]
fn host_stack_limits() -> Option<(usize, usize)> {
    None
}

extern "win64" fn get_stack_limits(low: usize, high: usize) {
    if !writable(low, 8) || !writable(high, 8) || low.abs_diff(high) < 8 {
        set_last_error(998);
        return;
    }
    let Some((start, end)) = host_stack_limits() else {
        set_last_error(50);
        return;
    };
    unsafe {
        std::ptr::write_unaligned(low as *mut usize, start);
        std::ptr::write_unaligned(high as *mut usize, end);
    }
}

extern "win64" fn set_unhandled_filter(callback: usize) -> usize {
    super::native_sync::replace_unhandled_filter(callback).unwrap_or_else(|| {
        set_last_error(50);
        0
    })
}

extern "win64" fn initialize_slist(head: usize) {
    if head & 15 != 0 || !writable(head, 16) {
        set_last_error(998);
        return;
    }
    // Initialization is exclusive to the caller. Subsequent list mutations are interlocked.
    unsafe { std::ptr::write(head as *mut [u64; 2], [0, 0]) };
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
        152 => get_local_time as extern "win64" fn(usize) as usize,
        153 => filetime_to_system as extern "win64" fn(usize, usize) -> i32 as usize,
        154 => system_to_filetime as extern "win64" fn(usize, usize) -> i32 as usize,
        155 => time64 as extern "win64" fn(usize) -> i64 as usize,
        156 => difftime64 as extern "win64" fn(i64, i64) -> f64 as usize,
        159 => get_stack_limits as extern "win64" fn(usize, usize) as usize,
        160 => set_unhandled_filter as extern "win64" fn(usize) -> usize as usize,
        198 => initialize_slist as extern "win64" fn(usize) as usize,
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
