//! Native UCRT startup and allocator subset.
use std::cell::{Cell, RefCell};
use std::collections::HashMap;
use std::sync::{Arc, Mutex};

use super::{native_thread, native_win32};

const EINVAL: i32 = 22;
const ENOMEM: i32 = 12;
const MAX_INITIALIZERS: usize = 4096;

#[derive(Clone, Copy)]
pub struct ImageRanges {
    pub code: (usize, usize),
    pub table: (usize, usize),
}

thread_local! {
    static ERRNO: Cell<i32> = const { Cell::new(0) };
    static IMAGES: RefCell<Vec<ImageRanges>> = const { RefCell::new(Vec::new()) };
    static EXIT_TABLES: RefCell<Option<HashMap<usize, Vec<usize>>>> = const { RefCell::new(None) };
    static NORMAL_EXIT: RefCell<Option<ExitQueue>> = const { RefCell::new(None) };
    static INVALID_TABLE: Cell<bool> = const { Cell::new(false) };
    static STREAM_CLEANUP: Cell<Option<StreamCleanup>> = const { Cell::new(None) };
}

pub type StreamCleanup = extern "C" fn() -> i32;
type ExitQueue = Arc<Mutex<NormalExit>>;

pub fn with_stream_cleanup(cleanup: StreamCleanup, run: impl FnOnce() -> u32) -> u32 {
    with_optional_stream_cleanup(Some(cleanup), run)
}

fn with_optional_stream_cleanup(cleanup: Option<StreamCleanup>, run: impl FnOnce() -> u32) -> u32 {
    struct RestoreStreams(Option<StreamCleanup>);
    impl Drop for RestoreStreams {
        fn drop(&mut self) {
            STREAM_CLEANUP.with(|active| active.set(self.0));
        }
    }
    let _restore = RestoreStreams(STREAM_CLEANUP.with(|active| active.replace(cleanup)));
    run()
}

#[derive(Default)]
struct NormalExit {
    queued: Vec<usize>,
    total: usize,
    draining: bool,
}

struct Restore(
    Vec<ImageRanges>,
    bool,
    Option<HashMap<usize, Vec<usize>>>,
    Option<ExitQueue>,
);

impl Drop for Restore {
    fn drop(&mut self) {
        IMAGES.with(|images| images.replace(std::mem::take(&mut self.0)));
        INVALID_TABLE.with(|fault| fault.set(self.1));
        EXIT_TABLES.with(|tables| tables.replace(self.2.take()));
        NORMAL_EXIT.with(|exit| exit.replace(self.3.take()));
    }
}

pub fn with_images(images: Vec<ImageRanges>, run: impl FnOnce() -> u32) -> u32 {
    let _restore = Restore(
        IMAGES.with(|active| active.replace(images)),
        INVALID_TABLE.with(|fault| fault.replace(false)),
        EXIT_TABLES.with(|tables| tables.replace(Some(HashMap::new()))),
        NORMAL_EXIT.with(|exit| exit.replace(Some(Arc::default()))),
    );
    let result = run();
    if INVALID_TABLE.with(Cell::get) {
        0x8007_0057
    } else {
        result
    }
}

pub(super) fn image_ranges() -> Vec<ImageRanges> {
    IMAGES.with(|images| images.borrow().clone())
}

pub(super) fn attach_worker(run: impl FnOnce() -> u32 + Send) -> impl FnOnce() -> u32 + Send {
    let images = image_ranges();
    let queue = NORMAL_EXIT.with(|active| active.borrow().clone());
    let cleanup = STREAM_CLEANUP.with(Cell::get);
    move || {
        struct RestoreWorker(Vec<ImageRanges>, Option<ExitQueue>);
        impl Drop for RestoreWorker {
            fn drop(&mut self) {
                IMAGES.with(|images| images.replace(std::mem::take(&mut self.0)));
                NORMAL_EXIT.with(|exit| exit.replace(self.1.take()));
            }
        }
        let _restore = RestoreWorker(
            IMAGES.with(|active| active.replace(images)),
            NORMAL_EXIT.with(|active| active.replace(queue)),
        );
        with_optional_stream_cleanup(cleanup, run)
    }
}

pub fn with_errno<T>(run: impl FnOnce() -> T) -> T {
    struct RestoreErrno(i32);
    impl Drop for RestoreErrno {
        fn drop(&mut self) {
            ERRNO.with(|errno| errno.set(self.0));
        }
    }
    let _restore = RestoreErrno(ERRNO.with(|errno| errno.replace(0)));
    run()
}

pub(super) fn set_errno(value: i32) {
    ERRNO.with(|errno| errno.set(value));
}

pub(super) fn errno_value() -> i32 {
    ERRNO.with(Cell::get)
}

extern "win64" fn errno() -> *mut i32 {
    ERRNO.with(Cell::as_ptr)
}

pub(super) fn allocate(size: usize, zeroed: bool) -> usize {
    let address = native_thread::allocate_crt(size, zeroed);
    if address == 0 {
        set_errno(ENOMEM);
    }
    address
}

extern "win64" fn malloc(size: usize) -> usize {
    allocate(size, false)
}

extern "win64" fn calloc(count: usize, size: usize) -> usize {
    match count.checked_mul(size) {
        Some(bytes) => allocate(bytes, true),
        None => {
            set_errno(ENOMEM);
            0
        }
    }
}

extern "win64" fn free(address: usize) {
    if !native_thread::release_crt(address) {
        set_errno(EINVAL);
    }
}

extern "win64" fn realloc(address: usize, size: usize) -> usize {
    if address == 0 {
        return malloc(size);
    }
    if size == 0 {
        free(address);
        return 0;
    }
    native_thread::resize_crt(address, size).unwrap_or_else(|error| {
        set_errno(error);
        0
    })
}

fn initializer_table(first: usize, end: usize) -> Option<Vec<usize>> {
    let bytes = end.checked_sub(first)?;
    if first % 8 != 0 || bytes % 8 != 0 || bytes / 8 > MAX_INITIALIZERS {
        return None;
    }
    let image = IMAGES.with(|images| {
        images
            .borrow()
            .iter()
            .copied()
            .find(|image| first >= image.table.0 && end <= image.table.1)
    })?;
    let entries = unsafe { std::slice::from_raw_parts(first as *const usize, bytes / 8) };
    if entries
        .iter()
        .any(|&address| address != 0 && !(image.code.0..image.code.1).contains(&address))
    {
        return None;
    }
    Some(
        entries
            .iter()
            .copied()
            .filter(|&address| address != 0)
            .collect(),
    )
}

extern "win64" fn initterm_e(first: usize, end: usize) -> i32 {
    let Some(entries) = initializer_table(first, end) else {
        set_errno(EINVAL);
        return EINVAL;
    };
    for address in entries {
        let init: extern "win64" fn() -> i32 = unsafe { std::mem::transmute(address) };
        let result = init();
        if result != 0 {
            return result;
        }
    }
    0
}

extern "win64" fn initterm(first: usize, end: usize) {
    let Some(entries) = initializer_table(first, end) else {
        set_errno(EINVAL);
        INVALID_TABLE.with(|fault| fault.set(true));
        return;
    };
    for address in entries {
        let init: extern "win64" fn() = unsafe { std::mem::transmute(address) };
        init();
    }
}

fn valid_exit_table(address: usize) -> bool {
    address % std::mem::align_of::<usize>() == 0
        && native_win32::writable(address, 3 * std::mem::size_of::<usize>())
}

extern "win64" fn initialize_onexit_table(table: usize) -> i32 {
    if !valid_exit_table(table) {
        return -1;
    }
    EXIT_TABLES.with(|tables| {
        let mut active = tables.borrow_mut();
        let Some(tables) = active.as_mut() else {
            return -1;
        };
        if tables.contains_key(&table) {
            return 0;
        }
        if tables.len() >= MAX_INITIALIZERS || tables.try_reserve(1).is_err() {
            return -1;
        }
        // The Win64 CRT table is opaque to the guest. Own its callbacks in this scope.
        unsafe { (table as *mut [usize; 3]).write([0; 3]) };
        tables.insert(table, Vec::new());
        0
    })
}

pub(super) fn owned_callback(callback: usize) -> bool {
    IMAGES.with(|images| {
        images
            .borrow()
            .iter()
            .any(|image| (image.code.0..image.code.1).contains(&callback))
    })
}

extern "win64" fn register_onexit_function(table: usize, callback: usize) -> i32 {
    if !valid_exit_table(table) || !owned_callback(callback) {
        return -1;
    }
    EXIT_TABLES.with(|tables| {
        let mut active = tables.borrow_mut();
        let Some(entries) = active.as_mut().and_then(|tables| tables.get_mut(&table)) else {
            return -1;
        };
        if entries.len() >= MAX_INITIALIZERS || entries.try_reserve(1).is_err() {
            return -1;
        }
        entries.push(callback);
        0
    })
}

extern "win64" fn execute_onexit_table(table: usize) -> i32 {
    if !valid_exit_table(table) {
        return -1;
    }
    let entries = EXIT_TABLES.with(|tables| {
        tables
            .borrow_mut()
            .as_mut()
            .and_then(|tables| tables.remove(&table))
    });
    let Some(entries) = entries else { return -1 };
    // Release the table borrow before entering guest code.
    for address in entries.into_iter().rev() {
        let callback: extern "win64" fn() -> i32 = unsafe { std::mem::transmute(address) };
        callback();
    }
    0
}

extern "win64" fn crt_atexit(callback: usize) -> i32 {
    if !owned_callback(callback) {
        return -1;
    }
    NORMAL_EXIT.with(|exit| {
        let scope = exit.borrow();
        let Some(exit) = scope.as_ref() else {
            return -1;
        };
        let mut exit = exit.lock().unwrap();
        if exit.total == MAX_INITIALIZERS || exit.queued.try_reserve(1).is_err() {
            return -1;
        }
        exit.total += 1;
        exit.queued.push(callback);
        0
    })
}

pub fn run_normal_exit() {
    let Some(exit) = NORMAL_EXIT.with(|scope| scope.borrow().clone()) else {
        return;
    };
    if std::mem::replace(&mut exit.lock().unwrap().draining, true) {
        return;
    }
    loop {
        let next = exit.lock().unwrap().queued.pop();
        let Some(address) = next else {
            if let Some(cleanup) = STREAM_CLEANUP.with(Cell::get) {
                let result = cleanup();
                if result != 0 {
                    set_errno(result);
                }
            }
            exit.lock().unwrap().draining = false;
            return;
        };
        let callback: extern "win64" fn() = unsafe { std::mem::transmute(address) };
        callback();
    }
}

extern "win64" fn scoped_cexit() {
    if NORMAL_EXIT.with(|scope| scope.borrow().is_none()) {
        set_errno(EINVAL);
        return;
    }
    run_normal_exit();
}

extern "win64" fn guest_set_errno(value: i32) -> i32 {
    set_errno(value);
    0
}

pub fn address(id: u32) -> usize {
    match id {
        30 => initterm_e as extern "win64" fn(usize, usize) -> i32 as usize,
        31 => initterm as extern "win64" fn(usize, usize) as usize,
        32 => errno as extern "win64" fn() -> *mut i32 as usize,
        33 => malloc as extern "win64" fn(usize) -> usize as usize,
        34 => calloc as extern "win64" fn(usize, usize) -> usize as usize,
        35 => realloc as extern "win64" fn(usize, usize) -> usize as usize,
        36 => free as extern "win64" fn(usize) as usize,
        84 => initialize_onexit_table as extern "win64" fn(usize) -> i32 as usize,
        85 => register_onexit_function as extern "win64" fn(usize, usize) -> i32 as usize,
        86 => execute_onexit_table as extern "win64" fn(usize) -> i32 as usize,
        157 => crt_atexit as extern "win64" fn(usize) -> i32 as usize,
        158 => guest_set_errno as extern "win64" fn(i32) -> i32 as usize,
        224 => scoped_cexit as extern "win64" fn() as usize,
        _ => 0,
    }
}
