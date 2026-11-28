//! Win64 vtable subset for the synthetic DirectStorage fixture.
use std::{cell::Cell, hint::black_box, ptr};

use super::HostDispatch;

const REQUEST_SIZE: usize = 0x48;
const E_PENDING: u32 = 0x8000_000a;
const E_INVALIDARG: u32 = 0x8007_0057;
const OPEN_FILE: u32 = 0x100;
const CLOSE_FILE: u32 = 0x101;
const FILE_OFFSET: usize = 0x20;
const E_FAIL: u32 = 0x8000_4005;

// The fixture owns the allocation. The last reference closes its host handle.
#[repr(C)]
struct File {
    vtable: &'static FileMethods,
    dispatch: HostDispatch,
    handle: Cell<u32>,
    references: Cell<u32>,
}

#[repr(C)]
struct FileMethods {
    query_interface: usize,
    add_ref: extern "win64" fn(&File) -> u32,
    release: extern "win64" fn(&File) -> u32,
}

extern "win64" fn add_ref(file: &File) -> u32 {
    let count = file.references.get();
    if count == 0 || count == u32::MAX {
        return 0;
    }
    file.references.set(count + 1);
    count + 1
}

extern "win64" fn release(file: &File) -> u32 {
    let count = file.references.get();
    if count == 0 {
        return 0;
    }
    file.references.set(count - 1);
    if count == 1 {
        (file.dispatch)(CLOSE_FILE, file.handle.replace(0).into(), 0, 0, 0, 0, 0);
    }
    count - 1
}

static FILE: FileMethods = FileMethods {
    query_interface: 0,
    add_ref,
    release,
};

#[repr(C)]
struct QueueDesc {
    source_type: u64,
    capacity: u16,
    priority: i8,
    name: *const u8,
    extra: u64,
}

#[repr(C)]
struct Status {
    vtable: &'static StatusMethods,
    result: Cell<u32>,
}

#[repr(C)]
struct StatusMethods {
    reserved: [usize; 3],
    is_complete: extern "win64" fn(&Status, u32) -> bool,
    result: extern "win64" fn(&Status, u32) -> u32,
}

extern "win64" fn status_result(status: &Status, index: u32) -> u32 {
    if index == 0 {
        status.result.get()
    } else {
        E_INVALIDARG
    }
}

extern "win64" fn is_complete(status: &Status, index: u32) -> bool {
    index == 0 && status_result(status, index) != E_PENDING
}

static STATUS: StatusMethods = StatusMethods {
    reserved: [0; 3],
    is_complete,
    result: status_result,
};

#[repr(C)]
struct Queue<'a> {
    vtable: &'static QueueMethods,
    dispatch: HostDispatch,
    status: &'a Status,
    first_error: Cell<u32>,
    file: &'a File,
    pending_files: Cell<u32>,
    marked: Cell<bool>,
}

#[repr(C)]
struct QueueMethods {
    reserved: [usize; 3],
    enqueue_request: extern "win64" fn(&Queue<'_>, &[u8; REQUEST_SIZE]),
    enqueue_status: extern "win64" fn(&Queue<'_>, &Status, u32),
    fence: usize,
    submit: extern "win64" fn(&Queue<'_>),
}

impl Queue<'_> {
    fn record_error(&self, result: u32) {
        if result != 0 && self.first_error.get() == 0 {
            self.first_error.set(result);
        }
    }
}

extern "win64" fn enqueue_request(queue: &Queue<'_>, request: &[u8; REQUEST_SIZE]) {
    let file = queue.file;
    let pointer = u64::from_le_bytes(request[FILE_OFFSET..FILE_OFFSET + 8].try_into().unwrap());
    if pointer != ptr::from_ref(file) as u64 || (file.vtable.add_ref)(file) == 0 {
        queue.record_error(E_INVALIDARG);
        return;
    }
    let mut record = *request;
    record[FILE_OFFSET..FILE_OFFSET + 8]
        .copy_from_slice(&u64::from(file.handle.get()).to_le_bytes());
    let result = (queue.dispatch)(
        0x18,
        record.as_ptr() as u64,
        REQUEST_SIZE as u64,
        0,
        0,
        0,
        0,
    );
    if result == 0 {
        queue.pending_files.set(queue.pending_files.get() + 1);
    } else {
        (file.vtable.release)(file);
    }
    queue.record_error(result);
}

extern "win64" fn enqueue_status(queue: &Queue<'_>, status: &Status, index: u32) {
    if !ptr::eq(queue.status, status) || index != 0 || queue.marked.replace(true) {
        queue.record_error(E_INVALIDARG);
        return;
    }
    status.result.set(E_PENDING);
    queue.record_error((queue.dispatch)(0x20, index.into(), 0, 0, 0, 0, 0));
}

extern "win64" fn submit(queue: &Queue<'_>) {
    queue.record_error((queue.dispatch)(0x30, 0, 0, 0, 0, 0, 0));
    for _ in 0..queue.pending_files.replace(0) {
        (queue.file.vtable.release)(queue.file);
    }
    if queue.marked.replace(false) {
        queue.status.result.set(queue.first_error.replace(0));
    }
}

static QUEUE: QueueMethods = QueueMethods {
    reserved: [0; 3],
    enqueue_request,
    enqueue_status,
    fence: 0,
    submit,
};

thread_local! {
    static FIXTURE_FACTORY: Cell<Option<(usize, usize)>> = const { Cell::new(None) };
}

struct RestoreFactory(Option<(usize, usize)>);

impl Drop for RestoreFactory {
    fn drop(&mut self) {
        FIXTURE_FACTORY.with(|factory| factory.set(self.0));
    }
}

extern "win64" fn get_factory(iid: usize, out: usize) -> u32 {
    if !super::native_win32::writable(out, 8) {
        return E_INVALIDARG;
    }
    unsafe { ptr::write_unaligned(out as *mut usize, 0) };
    let Some((factory, fixture_iid)) = FIXTURE_FACTORY.with(Cell::get) else {
        return 0x8000_4001; // E_NOTIMPL
    };
    if iid != fixture_iid {
        return 0x8000_4002; // E_NOINTERFACE
    }
    unsafe { ptr::write_unaligned(out as *mut usize, factory) };
    0
}

pub fn fixture_factory_export() -> usize {
    get_factory as extern "win64" fn(usize, usize) -> u32 as usize
}

#[repr(C)]
struct Factory<'a> {
    vtable: &'static FactoryMethods,
    queue: &'a Queue<'a>,
    file: &'a File,
    path: *const u16,
    mapped: bool,
}

#[repr(C)]
struct FactoryMethods {
    reserved: [usize; 3],
    open_file: for<'a> extern "win64" fn(&Factory<'a>, *const u16, *const u8, *mut usize) -> u32,
    unused_after_open: usize,
    create_status: for<'a> extern "win64" fn(
        &Factory<'a>,
        u32,
        *const u8,
        *const u8,
        &mut Option<&'a Status>,
    ) -> u32,
    unused: [usize; 4],
    create_queue: for<'a> extern "win64" fn(
        &Factory<'a>,
        &QueueDesc,
        *const u8,
        &mut Option<&'a Queue<'a>>,
    ) -> u32,
}

// Fixture ABI, with explicit fixed-length UTF-16 storage owned by round_trip.
static ASSET_PATH: [u16; 15] = [
    68, 58, 92, 102, 105, 120, 116, 117, 114, 101, 46, 98, 105, 110, 0,
];

extern "win64" fn open_file<'a>(
    factory: &Factory<'a>,
    path: *const u16,
    iid: *const u8,
    out: *mut usize,
) -> u32 {
    if out.is_null() || (factory.mapped && !super::native_win32::writable(out as usize, 8)) {
        return E_INVALIDARG;
    }
    unsafe { ptr::write_unaligned(out, 0) };
    let file = factory.file;
    if !ptr::eq(path, factory.path) || !iid.is_null() || file.references.get() != 0 {
        return E_INVALIDARG;
    }
    let mut handle = 0u32;
    let result = (file.dispatch)(
        OPEN_FILE,
        path as u64,
        ASSET_PATH.len() as u64,
        ptr::from_mut(&mut handle) as u64,
        0,
        0,
        0,
    );
    if result != 0 {
        return result;
    }
    if handle == 0 {
        return E_FAIL;
    }
    file.handle.set(handle);
    file.references.set(1);
    unsafe { ptr::write_unaligned(out, ptr::from_ref(file) as usize) };
    0
}

extern "win64" fn create_status<'a>(
    factory: &Factory<'a>,
    capacity: u32,
    _name: *const u8,
    _iid: *const u8,
    out: &mut Option<&'a Status>,
) -> u32 {
    *out = None;
    if capacity != 1 {
        return E_INVALIDARG;
    }
    *out = Some(factory.queue.status);
    0
}

extern "win64" fn create_queue<'a>(
    factory: &Factory<'a>,
    desc: &QueueDesc,
    _iid: *const u8,
    out: &mut Option<&'a Queue<'a>>,
) -> u32 {
    *out = None;
    if desc.capacity < 2 {
        return E_INVALIDARG;
    }
    *out = Some(factory.queue);
    0
}

static FACTORY: FactoryMethods = FactoryMethods {
    reserved: [0; 3],
    open_file,
    unused_after_open: 0,
    create_status,
    unused: [0; 4],
    create_queue,
};

fn with_factory<T>(
    dispatch: HostDispatch,
    path: *const u16,
    mapped: bool,
    run: impl FnOnce(&Factory<'_>) -> T,
) -> T {
    let status = Status {
        vtable: black_box(&STATUS),
        result: Cell::new(0),
    };
    let file = File {
        vtable: black_box(&FILE),
        dispatch,
        handle: Cell::new(0),
        references: Cell::new(0),
    };
    let queue = Queue {
        vtable: black_box(&QUEUE),
        dispatch,
        status: &status,
        first_error: Cell::new(0),
        file: &file,
        pending_files: Cell::new(0),
        marked: Cell::new(false),
    };
    let factory = Factory {
        vtable: black_box(&FACTORY),
        queue: &queue,
        file: &file,
        path,
        mapped,
    };
    let result = run(&factory);
    if file.references.get() != 0 {
        // The gateway's scope owns the fixture even if the guest omitted Release.
        file.references.set(1);
        release(&file);
    }
    result
}

pub fn with_mapped_factory<T>(
    dispatch: HostDispatch,
    path: usize,
    iid: usize,
    run: impl FnOnce() -> T,
) -> T {
    with_factory(dispatch, path as *const u16, true, |factory| {
        let installed = Some((ptr::from_ref(factory) as usize, iid));
        let _restore = RestoreFactory(FIXTURE_FACTORY.with(|active| active.replace(installed)));
        run()
    })
}

pub extern "win64" fn round_trip(dispatch: HostDispatch, request: &[u8; REQUEST_SIZE]) -> u32 {
    with_factory(dispatch, ASSET_PATH.as_ptr(), false, |factory| {
        submit_fixture(factory, request)
    })
}

fn submit_fixture(factory: &Factory<'_>, request: &[u8; REQUEST_SIZE]) -> u32 {
    let null = ptr::null();
    let desc = QueueDesc {
        source_type: 0,
        capacity: 2,
        priority: 0,
        name: null,
        extra: 1,
    };
    let mut queue_ref = None;
    let mut status_ref = None;
    let rc = (factory.vtable.create_queue)(factory, &desc, null, &mut queue_ref);
    if rc != 0 {
        return rc;
    }
    let rc = (factory.vtable.create_status)(factory, 1, null, null, &mut status_ref);
    if rc != 0 {
        return rc;
    }

    let (Some(queue), Some(status)) = (queue_ref, status_ref) else {
        return E_FAIL;
    };
    let mut file_ref = 0;
    let rc = (factory.vtable.open_file)(factory, ASSET_PATH.as_ptr(), null, &mut file_ref);
    if rc != 0 {
        return rc;
    }
    let file = factory.file;
    if file_ref != ptr::from_ref(file) as usize {
        return E_FAIL;
    }
    let mut record = *request;
    // The fixture supplies a valid file pointer when its source field is zero.
    if record[FILE_OFFSET..FILE_OFFSET + 8] == [0; 8] {
        record[FILE_OFFSET..FILE_OFFSET + 8]
            .copy_from_slice(&(ptr::from_ref(file) as u64).to_le_bytes());
    }
    (queue.vtable.enqueue_request)(queue, &record);
    let refs = (file.vtable.release)(file);
    (queue.vtable.enqueue_status)(queue, status, 0);
    let pending =
        !(status.vtable.is_complete)(status, 0) && (status.vtable.result)(status, 0) == E_PENDING;
    let expected_refs = queue.pending_files.get();
    (queue.vtable.submit)(queue);
    if !pending || refs != expected_refs || file.references.get() != 0 {
        return E_FAIL;
    }
    if !(status.vtable.is_complete)(status, 0) {
        return E_FAIL;
    }
    (status.vtable.result)(status, 0)
}

const _: () = {
    assert!(std::mem::offset_of!(FileMethods, release) == 0x10);
    assert!(std::mem::offset_of!(FactoryMethods, open_file) == 0x18);
    assert!(std::mem::offset_of!(QueueMethods, enqueue_request) == 0x18);
    assert!(std::mem::offset_of!(QueueMethods, enqueue_status) == 0x20);
    assert!(std::mem::offset_of!(QueueMethods, submit) == 0x30);
    assert!(std::mem::offset_of!(FactoryMethods, create_status) == 0x28);
    assert!(std::mem::offset_of!(FactoryMethods, create_queue) == 0x50);
    assert!(std::mem::offset_of!(StatusMethods, result) == 0x20);
};
