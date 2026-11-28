//! Win64 vtable subset for the synthetic DirectStorage fixture.
use std::{cell::Cell, hint::black_box, ptr};

use super::HostDispatch;

const REQUEST_SIZE: usize = 0x48;
const E_PENDING: u32 = 0x8000_000a;
const E_INVALIDARG: u32 = 0x8007_0057;
const E_FAIL: u32 = 0x8000_4005;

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
    let result = (queue.dispatch)(
        0x18,
        request.as_ptr() as u64,
        REQUEST_SIZE as u64,
        0,
        0,
        0,
        0,
    );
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

#[repr(C)]
struct Factory<'a> {
    vtable: &'static FactoryMethods,
    queue: &'a Queue<'a>,
}

#[repr(C)]
struct FactoryMethods {
    reserved: [usize; 5],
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
    reserved: [0; 5],
    create_status,
    unused: [0; 4],
    create_queue,
};

pub extern "win64" fn round_trip(dispatch: HostDispatch, request: &[u8; REQUEST_SIZE]) -> u32 {
    let status = Status {
        vtable: black_box(&STATUS),
        result: Cell::new(0),
    };
    let queue = Queue {
        vtable: black_box(&QUEUE),
        dispatch,
        status: &status,
        first_error: Cell::new(0),
        marked: Cell::new(false),
    };
    let factory = Factory {
        vtable: black_box(&FACTORY),
        queue: &queue,
    };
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
    let rc = (factory.vtable.create_queue)(&factory, &desc, null, &mut queue_ref);
    if rc != 0 {
        return rc;
    }
    let rc = (factory.vtable.create_status)(&factory, 1, null, null, &mut status_ref);
    if rc != 0 {
        return rc;
    }

    let (Some(queue), Some(status)) = (queue_ref, status_ref) else {
        return E_FAIL;
    };
    (queue.vtable.enqueue_request)(queue, request);
    (queue.vtable.enqueue_status)(queue, status, 0);
    if (status.vtable.is_complete)(status, 0) || (status.vtable.result)(status, 0) != E_PENDING {
        return E_FAIL;
    }
    (queue.vtable.submit)(queue);
    if !(status.vtable.is_complete)(status, 0) {
        return E_FAIL;
    }
    (status.vtable.result)(status, 0)
}

const _: () = {
    assert!(std::mem::offset_of!(QueueMethods, enqueue_request) == 0x18);
    assert!(std::mem::offset_of!(QueueMethods, enqueue_status) == 0x20);
    assert!(std::mem::offset_of!(QueueMethods, submit) == 0x30);
    assert!(std::mem::offset_of!(FactoryMethods, create_status) == 0x28);
    assert!(std::mem::offset_of!(FactoryMethods, create_queue) == 0x50);
    assert!(std::mem::offset_of!(StatusMethods, result) == 0x20);
};
