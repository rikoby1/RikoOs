//! Win64 vtable subset for the synthetic DirectStorage fixture.
use std::{cell::{Cell, RefCell}, hint::black_box, ptr};

use super::HostDispatch;

const REQUEST_SIZE: usize = 0x48;
const E_PENDING: u32 = 0x8000_000a;
const E_INVALIDARG: u32 = 0x8007_0057;
const E_OUTOFMEMORY: u32 = 0x8007_000e;
const MAX_STATUS_ENTRIES: u32 = 65_536;
const OPEN_FILE: u32 = 0x100;
const CLOSE_FILE: u32 = 0x101;
const DUPLICATE_ASSET_CALL: u32 = 0x102;
const INVALID_HANDLE: usize = usize::MAX;
const FILE_OFFSET: usize = 0x20;
const MIB: u32 = 1024 * 1024;
const FACTORY_X2: [u8; 16] = [
    0x11, 0x9d, 0x95, 0x62, 0x5f, 0xd4, 0x84, 0x48, 0xa0, 0xa3, 0xf7, 0x86, 0x2e, 0xa2, 0x43, 0xae,
];
const FILE_X: [u8; 16] = [
    0x9f, 0x4f, 0x70, 0x43, 0xc6, 0x27, 0x9f, 0x4a, 0x88, 0x15, 0xd1, 0x65, 0x27, 0x89, 0x4d, 0xf4,
];
const QUEUE_X1: [u8; 16] = [
    0x0c, 0xcb, 0x02, 0x3c, 0x50, 0xc0, 0x95, 0x41, 0x99, 0xa1, 0xa1, 0xce, 0x94, 0xba, 0x33, 0xc5,
];
const STATUS_X: [u8; 16] = [
    0x52, 0xd7, 0x66, 0xcd, 0x86, 0x27, 0xf7, 0x44, 0x90, 0x70, 0xe2, 0xa6, 0xfd, 0xad, 0x3f, 0x1b,
];
const UNKNOWN: [u8; 16] = [0, 0, 0, 0, 0, 0, 0, 0, 0xc0, 0, 0, 0, 0, 0, 0, 0x46];
const E_NOINTERFACE: u32 = 0x8000_4002;
const E_QUEUE_FULL: u32 = 0x8007_00aa; // HRESULT_FROM_WIN32(ERROR_BUSY) in this serial backend.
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
    query_interface: extern "win64" fn(&File, usize, usize) -> u32,
    add_ref: extern "win64" fn(&File) -> u32,
    release: extern "win64" fn(&File) -> u32,
    close: extern "win64" fn(&File),
    get_handle: extern "win64" fn(&File) -> usize,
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
        close_handle(file);
    }
    count - 1
}

fn close_handle(file: &File) {
    let handle = file.handle.replace(0);
    if handle != 0 {
        (file.dispatch)(CLOSE_FILE, handle.into(), 0, 0, 0, 0, 0);
    }
}

extern "win64" fn close_file(file: &File) {
    if file.handle.get() == 0 {
        return;
    }
    // Mapped fixture ownership keeps the only queue and file alive. Submit
    // already-accepted work before invalidating its backend source handle.
    if let Some(scope) = FIXTURE_FACTORY.with(Cell::get) {
        let factory = unsafe { &*(scope.factory as *const Factory<'_>) };
        if ptr::eq(factory.file, file)
            && (factory.queue.pending_files.get() != 0 || factory.queue.marked.get().is_some())
        {
            submit(factory.queue);
        }
    }
    close_handle(file);
}

extern "win64" fn get_handle(file: &File) -> usize {
    let handle = file.handle.get();
    if handle == 0 {
        super::native_win32::set_last_error(6);
        return INVALID_HANDLE;
    }
    super::native_host::invoke(DUPLICATE_ASSET_CALL, &[handle.into()], u64::MAX) as usize
}

extern "win64" fn file_query(file: &File, iid: usize, out: usize) -> u32 {
    query_object(iid, out, FILE_X, ptr::from_ref(file) as usize, || {
        add_ref(file)
    })
}

static FILE: FileMethods = FileMethods {
    query_interface: file_query,
    add_ref,
    release,
    close: close_file,
    get_handle,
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
    results: RefCell<Vec<u32>>,
    references: Cell<u32>,
}

#[repr(C)]
struct StatusMethods {
    query_interface: extern "win64" fn(&Status, usize, usize) -> u32,
    add_ref: extern "win64" fn(&Status) -> u32,
    release: extern "win64" fn(&Status) -> u32,
    is_complete: extern "win64" fn(&Status, u32) -> bool,
    result: extern "win64" fn(&Status, u32) -> u32,
}

extern "win64" fn status_result(status: &Status, index: u32) -> u32 {
    if status.references.get() == 0 {
        return E_INVALIDARG;
    }
    status.results.borrow().get(index as usize).copied().unwrap_or(E_INVALIDARG)
}

extern "win64" fn is_complete(status: &Status, index: u32) -> bool {
    status.references.get() != 0
        && status.results.borrow().get(index as usize).is_some_and(|&result| result != E_PENDING)
}

fn retain(references: &Cell<u32>) -> u32 {
    let count = references.get();
    if count == 0 {
        return 0;
    }
    let Some(next) = count.checked_add(1) else {
        return 0;
    };
    references.set(next);
    next
}

fn drop_reference(references: &Cell<u32>) -> u32 {
    let next = references.get().saturating_sub(1);
    references.set(next);
    next
}

extern "win64" fn status_query(status: &Status, iid: usize, out: usize) -> u32 {
    query_object(iid, out, STATUS_X, ptr::from_ref(status) as usize, || {
        status_add_ref(status)
    })
}

extern "win64" fn status_add_ref(status: &Status) -> u32 {
    retain(&status.references)
}

extern "win64" fn status_release(status: &Status) -> u32 {
    drop_reference(&status.references)
}

static STATUS: StatusMethods = StatusMethods {
    query_interface: status_query,
    add_ref: status_add_ref,
    release: status_release,
    is_complete,
    result: status_result,
};

#[repr(C)]
struct Queue<'a> {
    vtable: &'static QueueMethods,
    dispatch: HostDispatch,
    status: &'a Status,
    first_error: Cell<u32>,
    next_error: Cell<u32>,
    capacity: Cell<u32>,
    file: &'a File,
    pending_files: Cell<u32>,
    marked: Cell<Option<u32>>,
    staging_bytes: Cell<u32>,
    references: Cell<u32>,
}

#[repr(C)]
struct QueueMethods {
    query_interface: extern "win64" fn(&Queue<'_>, usize, usize) -> u32,
    add_ref: extern "win64" fn(&Queue<'_>) -> u32,
    release: extern "win64" fn(&Queue<'_>) -> u32,
    enqueue_request: extern "win64" fn(&Queue<'_>, &[u8; REQUEST_SIZE]),
    enqueue_status: extern "win64" fn(&Queue<'_>, &Status, u32),
    fence: usize,
    submit: extern "win64" fn(&Queue<'_>),
    cancel: extern "win64" fn(&Queue<'_>, u64, u64),
}

impl Queue<'_> {
    fn record_error(&self, result: u32) {
        let target = if self.marked.get().is_some() { &self.next_error } else { &self.first_error };
        if result != 0 && target.get() == 0 {
            target.set(result);
        }
    }
}

extern "win64" fn enqueue_request(queue: &Queue<'_>, request: &[u8; REQUEST_SIZE]) {
    if queue.references.get() == 0 {
        return;
    }
    // Leave room for the single marker. Each accepted read consumes one slot.
    if queue.pending_files.get() >= queue.capacity.get() - 1 {
        queue.record_error(E_QUEUE_FULL);
        return;
    }
    let stored = u32::from_le_bytes(request[0x30..0x34].try_into().unwrap());
    if stored > queue.staging_bytes.get() {
        queue.record_error(E_INVALIDARG);
        return;
    }
    let file = queue.file;
    let pointer = u64::from_le_bytes(request[FILE_OFFSET..FILE_OFFSET + 8].try_into().unwrap());
    if pointer != ptr::from_ref(file) as u64
        || file.handle.get() == 0
        || (file.vtable.add_ref)(file) == 0
    {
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
    if queue.references.get() == 0 {
        return;
    }
    if !ptr::eq(queue.status, status)
        || index as usize >= status.results.borrow().len()
        || queue.marked.get().is_some()
        || status_add_ref(status) == 0
    {
        queue.record_error(E_INVALIDARG);
        return;
    }
    let result = (queue.dispatch)(0x20, index.into(), 0, 0, 0, 0, 0);
    if result != 0 {
        status.results.borrow_mut()[index as usize] = result;
        status_release(status);
        return;
    }
    queue.marked.set(Some(index));
    status.results.borrow_mut()[index as usize] = E_PENDING;
}

extern "win64" fn submit(queue: &Queue<'_>) {
    if queue.references.get() == 0 || (queue.pending_files.get() == 0 && !queue.marked.get().is_some()) {
        return;
    }
    let result = (queue.dispatch)(0x30, 0, 0, 0, 0, 0, 0);
    if queue.first_error.get() == 0 {
        queue.first_error.set(result);
    }
    for _ in 0..queue.pending_files.replace(0) {
        (queue.file.vtable.release)(queue.file);
    }
    if let Some(index) = queue.marked.take() {
        queue.status.results.borrow_mut()[index as usize] =
            queue.first_error.replace(queue.next_error.replace(0));
        status_release(queue.status);
    }
}

extern "win64" fn cancel(queue: &Queue<'_>, mask: u64, value: u64) {
    let pending = queue.pending_files.get();
    if queue.references.get() == 0 || pending == 0 {
        return;
    }
    let mut canceled = 0u32;
    let result = (queue.dispatch)(0x38, mask, value, ptr::from_mut(&mut canceled) as u64, 0, 0, 0);
    if result != 0 || canceled > pending {
        queue.record_error(if result != 0 { result } else { E_FAIL });
        return;
    }
    queue.pending_files.set(pending - canceled);
    for _ in 0..canceled {
        (queue.file.vtable.release)(queue.file);
    }
}

extern "win64" fn queue_query(queue: &Queue<'_>, iid: usize, out: usize) -> u32 {
    query_object(iid, out, QUEUE_X1, ptr::from_ref(queue) as usize, || {
        queue_add_ref(queue)
    })
}

extern "win64" fn queue_add_ref(queue: &Queue<'_>) -> u32 {
    retain(&queue.references)
}

extern "win64" fn queue_release(queue: &Queue<'_>) -> u32 {
    if queue.references.get() == 1 && (queue.pending_files.get() != 0 || queue.marked.get().is_some()) {
        submit(queue);
    }
    let count = drop_reference(&queue.references);
    if count == 0 {
        queue.first_error.set(0);
        queue.next_error.set(0);
        queue.capacity.set(0);
    }
    count
}

static QUEUE: QueueMethods = QueueMethods {
    query_interface: queue_query,
    add_ref: queue_add_ref,
    release: queue_release,
    enqueue_request,
    enqueue_status,
    fence: 0,
    submit,
    cancel,
};

#[derive(Clone, Copy)]
struct FactoryScope {
    factory: usize,
    iid_start: usize,
    iid_end: usize,
}

thread_local! {
    static FIXTURE_FACTORY: Cell<Option<FactoryScope>> = const { Cell::new(None) };
}

struct RestoreFactory(Option<FactoryScope>);
impl Drop for RestoreFactory {
    fn drop(&mut self) {
        FIXTURE_FACTORY.with(|factory| factory.set(self.0));
    }
}

fn scoped_iid(scope: FactoryScope, iid: usize) -> Option<[u8; 16]> {
    if iid < scope.iid_start || iid.checked_add(16)? > scope.iid_end {
        return None;
    }
    Some(unsafe { ptr::read_unaligned(iid as *const [u8; 16]) })
}

fn clear_factory_out(out: usize) -> bool {
    if !super::native_win32::writable(out, 8) {
        return false;
    }
    unsafe { ptr::write_unaligned(out as *mut usize, 0) };
    true
}

fn is_iid(iid: usize, expected: [u8; 16]) -> bool {
    FIXTURE_FACTORY
        .with(Cell::get)
        .and_then(|scope| scoped_iid(scope, iid))
        == Some(expected)
}

fn query_object(
    iid: usize,
    out: usize,
    expected: [u8; 16],
    object: usize,
    add_ref: impl FnOnce() -> u32,
) -> u32 {
    if !clear_factory_out(out) {
        return E_INVALIDARG;
    }
    if (!is_iid(iid, expected) && !is_iid(iid, UNKNOWN)) || add_ref() == 0 {
        return E_NOINTERFACE;
    }
    unsafe { ptr::write_unaligned(out as *mut usize, object) };
    0
}

fn correct_object_iid(factory: &Factory<'_>, iid: *const u8, expected: [u8; 16]) -> bool {
    if factory.mapped {
        is_iid(iid as usize, expected)
    } else {
        iid.is_null()
    }
}

extern "win64" fn get_factory(iid: usize, out: usize) -> u32 {
    if !clear_factory_out(out) {
        return E_INVALIDARG;
    }
    let Some(scope) = FIXTURE_FACTORY.with(Cell::get) else {
        return 0x8000_4001; // E_NOTIMPL
    };
    if scoped_iid(scope, iid) != Some(FACTORY_X2) {
        return E_NOINTERFACE;
    }
    let factory = unsafe { &*(scope.factory as *const Factory<'_>) };
    put_factory(factory, out)
}

fn put_factory(factory: &Factory<'_>, out: usize) -> u32 {
    if factory_add_ref(factory) == 0 {
        return E_FAIL;
    }
    unsafe { ptr::write_unaligned(out as *mut usize, ptr::from_ref(factory) as usize) };
    0
}

extern "win64" fn factory_query(factory: &Factory<'_>, iid: usize, out: usize) -> u32 {
    if !clear_factory_out(out) {
        return E_INVALIDARG;
    }
    let Some(scope) = FIXTURE_FACTORY.with(Cell::get) else {
        return E_NOINTERFACE;
    };
    if scope.factory != ptr::from_ref(factory) as usize
        || !matches!(scoped_iid(scope, iid), Some(FACTORY_X2 | UNKNOWN))
    {
        return E_NOINTERFACE;
    }
    put_factory(factory, out)
}

extern "win64" fn factory_add_ref(factory: &Factory<'_>) -> u32 {
    let Some(next) = factory.references.get().checked_add(1) else {
        return 0;
    };
    factory.references.set(next);
    next
}

extern "win64" fn factory_release(factory: &Factory<'_>) -> u32 {
    let next = factory.references.get().saturating_sub(1);
    factory.references.set(next);
    next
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
    references: Cell<u32>,
}

#[repr(C)]
struct FactoryMethods {
    query_interface: extern "win64" fn(&Factory<'_>, usize, usize) -> u32,
    add_ref: extern "win64" fn(&Factory<'_>) -> u32,
    release: extern "win64" fn(&Factory<'_>) -> u32,
    unsupported_create_queue: usize,
    open_file: for<'a> extern "win64" fn(&Factory<'a>, *const u16, *const u8, *mut usize) -> u32,
    create_status: for<'a> extern "win64" fn(
        &Factory<'a>,
        u32,
        *const u8,
        *const u8,
        &mut Option<&'a Status>,
    ) -> u32,
    unused_before_staging: [usize; 2],
    set_staging: extern "win64" fn(&Factory<'_>, u32) -> u32,
    unused_after_staging: usize,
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
    if factory.queue.staging_bytes.get() == 0 {
        return E_INVALIDARG;
    }
    if !correct_object_iid(factory, iid, FILE_X) {
        return E_NOINTERFACE;
    }
    if !ptr::eq(path, factory.path) || file.references.get() != 0 {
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
    iid: *const u8,
    out: &mut Option<&'a Status>,
) -> u32 {
    *out = None;
    if !correct_object_iid(factory, iid, STATUS_X) {
        return E_NOINTERFACE;
    }
    if !(1..=MAX_STATUS_ENTRIES).contains(&capacity) || factory.queue.status.references.get() != 0 {
        return E_INVALIDARG;
    }
    let status = factory.queue.status;
    let mut results = status.results.borrow_mut();
    results.clear();
    if results.try_reserve_exact(capacity as usize).is_err() {
        return E_OUTOFMEMORY;
    }
    results.resize(capacity as usize, E_PENDING);
    status.references.set(1);
    *out = Some(status);
    0
}

extern "win64" fn create_queue<'a>(
    factory: &Factory<'a>,
    desc: &QueueDesc,
    iid: *const u8,
    out: &mut Option<&'a Queue<'a>>,
) -> u32 {
    *out = None;
    if !correct_object_iid(factory, iid, QUEUE_X1) {
        return E_NOINTERFACE;
    }
    if desc.source_type != 0 || desc.extra != 1 {
        return 0x8000_4001;
    }
    if desc.capacity < 2
        || factory.queue.staging_bytes.get() == 0
        || factory.queue.references.get() != 0
    {
        return E_INVALIDARG;
    }
    factory.queue.capacity.set(desc.capacity.into());
    factory.queue.references.set(1);
    *out = Some(factory.queue);
    0
}

extern "win64" fn set_staging(factory: &Factory<'_>, bytes: u32) -> u32 {
    if bytes % MIB != 0 || !matches!(bytes / MIB, 0 | 16 | 20 | 24 | 28 | 32) {
        return E_INVALIDARG;
    }
    if factory.queue.references.get() != 0 || factory.file.references.get() != 0 {
        return E_FAIL;
    }
    factory.queue.staging_bytes.set(bytes);
    0
}

static FACTORY: FactoryMethods = FactoryMethods {
    query_interface: factory_query,
    add_ref: factory_add_ref,
    release: factory_release,
    unsupported_create_queue: 0,
    open_file,
    create_status,
    unused_before_staging: [0; 2],
    set_staging,
    unused_after_staging: 0,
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
        results: RefCell::new(Vec::new()),
        references: Cell::new(0),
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
        next_error: Cell::new(0),
        capacity: Cell::new(0),
        file: &file,
        pending_files: Cell::new(0),
        marked: Cell::new(None),
        staging_bytes: Cell::new(32 * MIB),
        references: Cell::new(0),
    };
    let factory = Factory {
        vtable: black_box(&FACTORY),
        queue: &queue,
        file: &file,
        path,
        mapped,
        references: Cell::new(0),
    };
    let result = run(&factory);
    if queue.references.get() != 0 {
        queue.references.set(1);
        queue_release(&queue);
    }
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
    iid_start: usize,
    iid_end: usize,
    run: impl FnOnce() -> T,
) -> T {
    with_factory(dispatch, path as *const u16, true, |factory| {
        let installed = Some(FactoryScope {
            factory: ptr::from_ref(factory) as usize,
            iid_start,
            iid_end,
        });
        let _restore = RestoreFactory(FIXTURE_FACTORY.with(|active| active.replace(installed)));
        run()
    })
}

pub fn round_trip(dispatch: HostDispatch, request: &[u8; REQUEST_SIZE], cancel_decoy: bool) -> u32 {
    with_factory(dispatch, ASSET_PATH.as_ptr(), false, |factory| {
        submit_fixture(factory, request, cancel_decoy)
    })
}

fn submit_fixture(factory: &Factory<'_>, request: &[u8; REQUEST_SIZE], cancel_decoy: bool) -> u32 {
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
    if cancel_decoy {
        let mut decoy = record;
        decoy[0x28..0x30].copy_from_slice(&(1u64 << 40).to_le_bytes());
        decoy[0x38..0x40].copy_from_slice(&0xa5u64.to_le_bytes());
        (queue.vtable.enqueue_request)(queue, &decoy);
        (queue.vtable.cancel)(queue, 0xf0, 0xa0);
        if queue.pending_files.get() != 0 || file.references.get() != 1 {
            return E_FAIL;
        }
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
    assert!(std::mem::offset_of!(FileMethods, close) == 0x18);
    assert!(std::mem::offset_of!(FileMethods, get_handle) == 0x20);
    assert!(std::mem::offset_of!(FactoryMethods, open_file) == 0x20);
    assert!(std::mem::offset_of!(QueueMethods, enqueue_request) == 0x18);
    assert!(std::mem::offset_of!(QueueMethods, enqueue_status) == 0x20);
    assert!(std::mem::offset_of!(QueueMethods, submit) == 0x30);
    assert!(std::mem::offset_of!(QueueMethods, cancel) == 0x38);
    assert!(std::mem::offset_of!(FactoryMethods, create_status) == 0x28);
    assert!(std::mem::offset_of!(FactoryMethods, create_queue) == 0x50);
    assert!(std::mem::offset_of!(StatusMethods, result) == 0x20);
};

#[cfg(test)]
mod tests {
    use super::*;

    #[derive(Default)]
    struct Backend {
        calls: Vec<u32>,
        reject_marker: bool,
    }

    thread_local! {
        static BACKEND: std::cell::RefCell<Backend> = Default::default();
    }

    extern "C" fn dispatch(event: u32, _a: u64, _b: u64, _c: u64, _d: u64, _e: u64, _f: u64) -> u32 {
        BACKEND.with(|backend| {
            let mut backend = backend.borrow_mut();
            backend.calls.push(event);
            if event == 0x20 && std::mem::take(&mut backend.reject_marker) {
                E_FAIL
            } else {
                0
            }
        })
    }

    #[test]
    fn bounded_queue_retries_rejected_marker_without_leaking_references() {
        BACKEND.with(|backend| {
            *backend.borrow_mut() = Backend { reject_marker: true, ..Backend::default() };
        });
        with_factory(dispatch, ASSET_PATH.as_ptr(), false, |factory| {
            let queue = factory.queue;
            let status = queue.status;
            let file = queue.file;
            let descriptor = QueueDesc {
                source_type: 0,
                capacity: 2,
                priority: 0,
                name: ptr::null(),
                extra: 1,
            };
            let mut output = None;
            assert_eq!(create_queue(factory, &descriptor, ptr::null(), &mut output), 0);
            assert!(output.is_some());
            file.handle.set(4);
            file.references.set(1);
            let mut status_ref = None;
            assert_eq!(create_status(factory, 2, ptr::null(), ptr::null(), &mut status_ref), 0);
            assert!(status_ref.is_some());
            assert!(!is_complete(status, 0));
            assert_eq!(status_result(status, 2), E_INVALIDARG);
            let mut request = [0; REQUEST_SIZE];
            request[FILE_OFFSET..FILE_OFFSET + 8].copy_from_slice(&(ptr::from_ref(file) as u64).to_le_bytes());

            enqueue_request(queue, &request);
            enqueue_request(queue, &request); // Capacity reserves the marker's slot.
            assert_eq!(file.references.get(), 2);
            enqueue_status(queue, status, 0); // Host rejects this marker.
            assert_eq!(status_result(status, 0), E_FAIL);
            assert_eq!(status.references.get(), 1);

            enqueue_status(queue, status, 1);
            assert_eq!(status_result(status, 1), E_PENDING);
            submit(queue);
            assert_eq!(status_result(status, 1), E_QUEUE_FULL);
            assert_eq!(status_result(status, 0), E_FAIL);
            assert_eq!((file.references.get(), status.references.get()), (1, 1));

            enqueue_status(queue, status, 0);
            enqueue_request(queue, &request);
            enqueue_request(queue, &request); // Error after this marker belongs to the next one.
            submit(queue);
            assert_eq!(status_result(status, 0), 0);
            enqueue_status(queue, status, 0);
            submit(queue);
            assert_eq!(status_result(status, 0), E_QUEUE_FULL);
            submit(queue); // A drained queue never invokes the host.
        });

        BACKEND.with(|backend| {
            assert_eq!(backend.borrow().calls, [0x18, 0x20, 0x20, 0x30, 0x20, 0x18, 0x30, 0x20, 0x30, CLOSE_FILE]);
        });
    }
}
