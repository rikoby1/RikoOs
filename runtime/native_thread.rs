//! Per-invocation process state for native PE fixtures.
use std::{
    alloc::{alloc, alloc_zeroed, dealloc, realloc, Layout},
    cell::RefCell,
    collections::BTreeMap,
    sync::{Arc, Mutex},
};

use super::native_win32::set_last_error;

const TLS_SLOTS: usize = 64;
const FLS_SLOTS: usize = 128;
const TLS_OUT_OF_INDEXES: u32 = u32::MAX;
const PROCESS_HEAP: usize = 1;
const MAX_HEAP_BYTES: usize = 16 * 1024 * 1024;
const MAX_HEAP_BLOCKS: usize = 4096;
const HEAP_ZERO_MEMORY: u32 = 8;
const ERROR_INVALID_PARAMETER: u32 = 87;
const ERROR_NOT_ENOUGH_MEMORY: u32 = 8;
const ERROR_NOT_SUPPORTED: u32 = 50;
const WORKER_ATTACH: u32 = 228;
const WORKER_DETACH: u32 = 229;

thread_local! {
    static ACTIVE: RefCell<Option<GuestThread>> = const { RefCell::new(None) };
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum HeapOwner {
    Win32,
    XboxDefault,
    Crt,
}

type HeapIndex = BTreeMap<usize, (Layout, HeapOwner)>;

#[derive(Clone, Copy)]
struct FiberSlot {
    callback: usize,
    value: usize,
    releasing: bool,
}

struct GuestThread {
    process_tls: Arc<Mutex<ProcessTls>>,
    tls: [Option<(u64, usize)>; TLS_SLOTS],
    attached_worker: bool,
    fls: [Option<FiberSlot>; FLS_SLOTS],
    draining_fls: bool,
    heap: HeapIndex,
    heap_bytes: usize,
}

struct ProcessTls {
    slots: [Option<u64>; TLS_SLOTS],
    generation: u64,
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
    let process = Arc::new(Mutex::new(ProcessTls { slots: [None; TLS_SLOTS], generation: 0 }));
    with_process(process, false, run)
}

fn with_process<T>(process_tls: Arc<Mutex<ProcessTls>>, attached_worker: bool, run: impl FnOnce() -> T) -> T {
    let state = GuestThread {
        process_tls,
        tls: [None; TLS_SLOTS],
        attached_worker,
        fls: [None; FLS_SLOTS],
        draining_fls: false,
        heap: HeapIndex::new(),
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
        let mut process = state.process_tls.lock().unwrap();
        let (Some(index), Some(generation)) = (
            process.slots.iter().position(Option::is_none), process.generation.checked_add(1),
        ) else {
            set_last_error(ERROR_NOT_ENOUGH_MEMORY);
            return TLS_OUT_OF_INDEXES;
        };
        process.generation = generation;
        process.slots[index] = Some(generation);
        index as u32
    })
}

extern "win64" fn tls_get(index: u32) -> usize {
    with_state(0, |state| {
        let process = state.process_tls.lock().unwrap();
        match process.slots.get(index as usize).copied().flatten() {
            Some(generation) => {
                set_last_error(0);
                state.tls[index as usize]
                    .filter(|&(owner, _)| owner == generation)
                    .map_or(0, |(_, value)| value)
            }
            None => {
                set_last_error(ERROR_INVALID_PARAMETER);
                0
            }
        }
    })
}

fn update_tls(index: u32, value: Option<usize>) -> i32 {
    with_state(0, |state| {
        let mut process = state.process_tls.lock().unwrap();
        let Some(slot) = process.slots.get_mut(index as usize).filter(|slot| slot.is_some()) else {
            set_last_error(ERROR_INVALID_PARAMETER);
            return 0;
        };
        state.tls[index as usize] = value.map(|value| (slot.unwrap(), value));
        if value.is_none() {
            *slot = None;
        }
        1
    })
}

extern "win64" fn tls_set(index: u32, value: usize) -> i32 {
    update_tls(index, Some(value))
}

extern "win64" fn tls_free(index: u32) -> i32 {
    update_tls(index, None)
}

extern "win64" fn run_joined_guest_worker(entry: usize, argument: usize, notify_modules: u32) -> u64 {
    use super::{native_crt, native_host, native_static_tls, native_sync, native_win32};
    if notify_modules > 1 || !native_crt::owned_callback(entry) {
        set_last_error(ERROR_INVALID_PARAMETER);
        return 0;
    }
    let process = with_state(None, |state| (!state.attached_worker).then(|| state.process_tls.clone()));
    let (Some(process), Some((begin, end))) = (process, native_win32::current_writable_range()) else {
        set_last_error(ERROR_NOT_SUPPORTED);
        return 0;
    };
    let dispatch = native_host::current_dispatch();
    if notify_modules == 1 && dispatch.is_none() {
        set_last_error(ERROR_NOT_SUPPORTED);
        return 0;
    }
    let guest = native_crt::attach_worker(move || {
        with_process(process, true, || native_crt::with_errno(|| {
            native_win32::with_writable(begin, end, || {
                native_host::with_dispatch(dispatch, || {
                    if notify_modules == 1 && native_host::invoke(WORKER_ATTACH, &[], 0) != 1 {
                        return 0x8007_045a;
                    }
                    let start: extern "win64" fn(usize) -> u32 = unsafe { std::mem::transmute(entry) };
                    let result = start(argument);
                    drain_fls();
                    if notify_modules == 1 && native_host::invoke(WORKER_DETACH, &[], 0) != 1 {
                        return 0x8007_045a;
                    }
                    result
                })
            })
        }))
    });
    let Some(run) = native_sync::attach_worker(guest) else {
        set_last_error(ERROR_NOT_SUPPORTED);
        return 0;
    };
    // Join before returning so the caller's sealed mappings and dispatcher stay live.
    match std::thread::Builder::new().stack_size(1024 * 1024).spawn(native_static_tls::attach_worker(run)) {
        Ok(worker) => match worker.join() {
            Ok(result) => (1 << 32) | u64::from(result),
            Err(_) => {
                set_last_error(ERROR_NOT_SUPPORTED);
                0
            }
        },
        Err(_) => {
            set_last_error(ERROR_NOT_ENOUGH_MEMORY);
            0
        }
    }
}

extern "win64" fn fls_alloc(callback: usize) -> u32 {
    if callback != 0 && !super::native_crt::owned_callback(callback) {
        set_last_error(ERROR_INVALID_PARAMETER);
        return TLS_OUT_OF_INDEXES;
    }
    with_state(TLS_OUT_OF_INDEXES, |state| {
        if state.draining_fls {
            set_last_error(ERROR_INVALID_PARAMETER);
            return TLS_OUT_OF_INDEXES;
        }
        let Some(index) = state.fls.iter().position(Option::is_none) else {
            set_last_error(ERROR_NOT_ENOUGH_MEMORY);
            return TLS_OUT_OF_INDEXES;
        };
        state.fls[index] = Some(FiberSlot { callback, value: 0, releasing: false });
        index as u32
    })
}

impl GuestThread {
    fn fiber_slot(&mut self, index: u32) -> Option<&mut FiberSlot> {
        self.fls.get_mut(index as usize)?.as_mut().filter(|slot| !slot.releasing)
    }
}

extern "win64" fn fls_get(index: u32) -> usize {
    with_state(0, |state| match state.fiber_slot(index) {
        Some(slot) => {
            set_last_error(0);
            slot.value
        }
        None => {
            set_last_error(ERROR_INVALID_PARAMETER);
            0
        }
    })
}

extern "win64" fn fls_set(index: u32, value: usize) -> i32 {
    with_state(0, |state| match state.fiber_slot(index) {
        Some(slot) => {
            slot.value = value;
            1
        }
        None => {
            set_last_error(ERROR_INVALID_PARAMETER);
            0
        }
    })
}

fn release_fls(index: u32, report_missing: bool) -> i32 {
    let Some(slot) = with_state(None, |state| {
        let slot = state.fiber_slot(index)?;
        slot.releasing = true;
        Some(*slot)
    }) else {
        if report_missing { set_last_error(ERROR_INVALID_PARAMETER); }
        return 0;
    };
    // Do not hold a borrow while calling the guest. It can use other live slots.
    if slot.callback != 0 && slot.value != 0 {
        let callback: unsafe extern "win64" fn(usize) = unsafe { std::mem::transmute(slot.callback) };
        unsafe { callback(slot.value) };
    }
    with_state((), |state| state.fls[index as usize] = None);
    1
}

extern "win64" fn fls_free(index: u32) -> i32 {
    release_fls(index, true)
}

pub fn drain_fls() {
    with_state((), |state| state.draining_fls = true);
    for index in 0..FLS_SLOTS as u32 {
        release_fls(index, false);
    }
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
        if size > MAX_HEAP_BYTES - state.heap_bytes || state.heap.len() >= MAX_HEAP_BLOCKS {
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

fn contains_span(heap: &HeapIndex, begin: usize, end: usize) -> bool {
    begin <= end
        && heap
            .range(..=begin)
            .next_back()
            .is_some_and(|(&base, (layout, _))| {
                base.checked_add(layout.size())
                    .is_some_and(|limit| end <= limit)
            })
}

pub fn heap_contains(begin: usize, end: usize) -> bool {
    ACTIVE.with(|state| {
        state
            .borrow()
            .as_ref()
            .is_some_and(|state| contains_span(&state.heap, begin, end))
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
        174 => fls_alloc as *const () as usize,
        175 => fls_get as *const () as usize,
        176 => fls_set as *const () as usize,
        177 => fls_free as *const () as usize,
        22 => xmem_alloc_default as extern "win64" fn(usize, u64) -> usize as usize,
        23 => xmem_free_default as extern "win64" fn(usize, u64) as usize,
        227 => run_joined_guest_worker as *const () as usize,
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

#[cfg(test)]
mod heap_index_tests {
    use super::*;

    #[test]
    fn finds_only_one_owned_block_after_removal_and_reuse() {
        let layout = Layout::from_size_align(16, 16).unwrap();
        let mut heap = HeapIndex::from([
            (64, (layout, HeapOwner::Crt)),
            (96, (layout, HeapOwner::XboxDefault)),
        ]);
        assert!(contains_span(&heap, 79, 80));
        assert!(!contains_span(&heap, 79, 81));
        assert!(!contains_span(&heap, 72, 113));
        assert!(!contains_span(&heap, 88, 89));
        assert!(contains_span(&heap, 96, 112));
        assert!(!contains_span(&heap, 100, 99));
        heap.remove(&96);
        assert!(!contains_span(&heap, 96, 112));
        heap.insert(
            96,
            (Layout::from_size_align(8, 16).unwrap(), HeapOwner::Win32),
        );
        assert!(contains_span(&heap, 96, 104));
        assert!(!contains_span(&heap, 96, 112));
    }

    #[test]
    #[ignore = "135,000-record timed synthetic metadata benchmark"]
    fn benchmark_heap_index_135k() {
        use std::{collections::HashMap, hint::black_box, time::Instant};
        const RECORDS: usize = 135_000;
        const QUERIES: usize = 8192;
        let layout = Layout::from_size_align(48, 16).unwrap();
        let entries = (1..=RECORDS).map(|id| (id * 64, (layout, HeapOwner::XboxDefault)));
        let tree: HeapIndex = entries.clone().collect();
        let linear: HashMap<_, _> = entries.collect();
        let queries: Vec<_> = (0..QUERIES)
            .map(|id| {
                let base = (1 + (id * 8917) % RECORDS) * 64;
                (base + 37, base + if id % 2 == 0 { 48 } else { 49 })
            })
            .collect();
        let compare = |contains: &dyn Fn(usize, usize) -> bool| {
            let start = Instant::now();
            let results: Vec<_> = queries
                .iter()
                .map(|&(begin, end)| black_box(contains(black_box(begin), black_box(end))))
                .collect();
            (start.elapsed(), results)
        };
        let (baseline, expected) = compare(&|begin, end| {
            linear
                .iter()
                .any(|(&base, (layout, _))| begin >= base && end <= base + layout.size())
        });
        let (indexed, actual) = compare(&|begin, end| contains_span(&tree, begin, end));
        assert_eq!(actual, expected);
        assert_eq!(actual.iter().filter(|&&found| found).count(), QUERIES / 2);
        println!(
            "records={RECORDS} queries={QUERIES} hash_scan_ns={} btree_ns={}",
            baseline.as_nanos(),
            indexed.as_nanos()
        );
    }
}
