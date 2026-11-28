//! Per-invocation process state for native PE fixtures.
use std::{
    alloc::{alloc, alloc_zeroed, dealloc, realloc, Layout},
    cell::RefCell,
    collections::HashMap,
};

use super::native_win32::set_last_error;

const TLS_SLOTS: usize = 64;
const TLS_OUT_OF_INDEXES: u32 = u32::MAX;
const PROCESS_HEAP: usize = 1;
const MAX_HEAP_BYTES: usize = 16 * 1024 * 1024;
const MAX_HEAP_BLOCKS: usize = 4096;
const HEAP_ZERO_MEMORY: u32 = 8;
const ERROR_INVALID_PARAMETER: u32 = 87;
const ERROR_NOT_ENOUGH_MEMORY: u32 = 8;
const ERROR_NOT_SUPPORTED: u32 = 50;

thread_local! {
    static ACTIVE: RefCell<Option<GuestThread>> = const { RefCell::new(None) };
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum HeapOwner {
    Win32,
    XboxDefault,
    Crt,
}

struct GuestThread {
    tls: [Option<usize>; TLS_SLOTS],
    heap: HashMap<usize, (Layout, HeapOwner)>,
    heap_bytes: usize,
}

impl Drop for GuestThread {
    fn drop(&mut self) {
        for (&address, &(layout, _)) in &self.heap {
            unsafe { dealloc(address as *mut u8, layout) };
        }
    }
}

struct Restore(Option<GuestThread>);

impl Drop for Restore {
    fn drop(&mut self) {
        ACTIVE.with(|state| {
            state.replace(self.0.take());
        });
    }
}

pub fn scope<T>(run: impl FnOnce() -> T) -> T {
    let state = GuestThread {
        tls: [None; TLS_SLOTS],
        heap: HashMap::new(),
        heap_bytes: 0,
    };
    let _restore = Restore(ACTIVE.with(|active| active.replace(Some(state))));
    run()
}

fn with_state<T>(fallback: T, run: impl FnOnce(&mut GuestThread) -> T) -> T {
    ACTIVE.with(|state| match state.borrow_mut().as_mut() {
        Some(state) => run(state),
        None => {
            set_last_error(ERROR_INVALID_PARAMETER);
            fallback
        }
    })
}

extern "win64" fn tls_alloc() -> u32 {
    with_state(TLS_OUT_OF_INDEXES, |state| {
        let Some(index) = state.tls.iter().position(Option::is_none) else {
            set_last_error(ERROR_NOT_ENOUGH_MEMORY);
            return TLS_OUT_OF_INDEXES;
        };
        state.tls[index] = Some(0);
        index as u32
    })
}

extern "win64" fn tls_get(index: u32) -> usize {
    with_state(0, |state| {
        match state.tls.get(index as usize).copied().flatten() {
            Some(value) => {
                set_last_error(0);
                value
            }
            None => {
                set_last_error(ERROR_INVALID_PARAMETER);
                0
            }
        }
    })
}

fn update_tls(index: u32, value: Option<usize>) -> i32 {
    with_state(0, |state| match state.tls.get_mut(index as usize) {
        Some(slot @ Some(_)) => {
            *slot = value;
            1
        }
        _ => {
            set_last_error(ERROR_INVALID_PARAMETER);
            0
        }
    })
}

extern "win64" fn tls_set(index: u32, value: usize) -> i32 {
    update_tls(index, Some(value))
}

extern "win64" fn tls_free(index: u32) -> i32 {
    update_tls(index, None)
}

extern "win64" fn get_process_heap() -> usize {
    with_state(0, |_| PROCESS_HEAP)
}

extern "win64" fn heap_alloc(heap: usize, flags: u32, size: usize) -> usize {
    if heap != PROCESS_HEAP || flags & !HEAP_ZERO_MEMORY != 0 {
        return 0;
    }
    allocate(size, flags == HEAP_ZERO_MEMORY, HeapOwner::Win32)
}

fn allocate(size: usize, zeroed: bool, owner: HeapOwner) -> usize {
    let size = size.max(1);
    with_state(0, |state| {
        if size > MAX_HEAP_BYTES - state.heap_bytes
            || state.heap.len() >= MAX_HEAP_BLOCKS
            || state.heap.try_reserve(1).is_err()
        {
            return 0;
        }
        let layout = Layout::from_size_align(size, 16).unwrap();
        let address = unsafe {
            if zeroed {
                alloc_zeroed(layout)
            } else {
                alloc(layout)
            }
        } as usize;
        if address != 0 {
            state.heap.insert(address, (layout, owner));
            state.heap_bytes += size;
        }
        address
    })
}

extern "win64" fn heap_free(heap: usize, flags: u32, address: usize) -> i32 {
    if heap != PROCESS_HEAP || flags != 0 {
        return 0;
    }
    release(address, HeapOwner::Win32)
}

fn release(address: usize, owner: HeapOwner) -> i32 {
    with_state(0, |state| {
        let Some(&(layout, actual_owner)) = state.heap.get(&address) else {
            return 0;
        };
        if actual_owner != owner {
            return 0;
        }
        state.heap.remove(&address);
        unsafe { dealloc(address as *mut u8, layout) };
        state.heap_bytes -= layout.size();
        1
    })
}

pub fn allocate_crt(size: usize, zeroed: bool) -> usize {
    allocate(size, zeroed, HeapOwner::Crt)
}

pub fn release_crt(address: usize) -> bool {
    address == 0 || release(address, HeapOwner::Crt) == 1
}

pub fn resize_crt(address: usize, size: usize) -> Result<usize, i32> {
    with_state(Err(22), |state| {
        let Some(&(layout, HeapOwner::Crt)) = state.heap.get(&address) else {
            return Err(22);
        };
        if size > MAX_HEAP_BYTES - (state.heap_bytes - layout.size()) {
            return Err(12);
        }
        let resized = unsafe { realloc(address as *mut u8, layout, size) } as usize;
        if resized == 0 {
            return Err(12);
        }
        state.heap.remove(&address);
        state.heap.insert(
            resized,
            (
                Layout::from_size_align(size, layout.align()).unwrap(),
                HeapOwner::Crt,
            ),
        );
        state.heap_bytes = state.heap_bytes - layout.size() + size;
        Ok(resized)
    })
}

pub fn heap_contains(begin: usize, end: usize) -> bool {
    ACTIVE.with(|state| {
        state.borrow().as_ref().is_some_and(|state| {
            state
                .heap
                .iter()
                .any(|(&base, (layout, _))| begin >= base && end <= base + layout.size())
        })
    })
}

extern "win64" fn xmem_alloc_default(size: usize, attributes: u64) -> usize {
    if attributes != 0 {
        set_last_error(ERROR_NOT_SUPPORTED);
        return 0;
    }
    let address = allocate(size, false, HeapOwner::XboxDefault);
    if address == 0 {
        set_last_error(ERROR_NOT_ENOUGH_MEMORY);
    }
    address
}

extern "win64" fn xmem_free_default(address: usize, attributes: u64) {
    if attributes != 0 {
        set_last_error(ERROR_NOT_SUPPORTED);
    } else if address != 0 && release(address, HeapOwner::XboxDefault) == 0 {
        set_last_error(ERROR_INVALID_PARAMETER);
    }
}

pub fn address(id: u32) -> usize {
    match id {
        12 => tls_alloc as extern "win64" fn() -> u32 as usize,
        13 => tls_get as extern "win64" fn(u32) -> usize as usize,
        14 => tls_set as extern "win64" fn(u32, usize) -> i32 as usize,
        15 => tls_free as extern "win64" fn(u32) -> i32 as usize,
        16 => get_process_heap as extern "win64" fn() -> usize as usize,
        17 => heap_alloc as extern "win64" fn(usize, u32, usize) -> usize as usize,
        18 => heap_free as extern "win64" fn(usize, u32, usize) -> i32 as usize,
        22 => xmem_alloc_default as extern "win64" fn(usize, u64) -> usize as usize,
        23 => xmem_free_default as extern "win64" fn(usize, u64) as usize,
        _ => 0,
    }
}

pub fn probe() -> bool {
    let tls = tls_alloc();
    if tls != 0
        || tls_get(tls) != 0
        || tls_set(tls, 0x1234) != 1
        || tls_get(tls) != 0x1234
        || tls_free(tls) != 1
        || tls_get(tls) != 0
        || tls_free(tls) != 0
        || tls_alloc() != tls
        || tls_get(tls) != 0
    {
        return false;
    }
    let heap = get_process_heap();
    let block = heap_alloc(heap, HEAP_ZERO_MEMORY, 16);
    if block == 0 || block & 15 != 0 {
        return false;
    }
    let data = unsafe { std::slice::from_raw_parts(block as *const u8, 16) };
    let zeroed = data == [0; 16];
    let allowed = heap_contains(block, block + 16) && !heap_contains(block, block + 17);
    zeroed
        && allowed
        && heap_alloc(heap, 0, MAX_HEAP_BYTES) == 0
        && heap_free(heap, 0, block) == 1
        && heap_free(heap, 0, block) == 0
        && !heap_contains(block, block + 16)
}
