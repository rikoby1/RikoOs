//! Invocation-scoped Win32 critical sections for attached guest workers.
use std::cell::RefCell;
use std::collections::{HashMap, VecDeque};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Condvar, Mutex};
use std::thread::{self, ThreadId};
use std::time::Duration;

use super::native_win32;

const SECTION_SIZE: usize = 40;
const MAX_SECTIONS: usize = 4096;
const NO_DEBUG_INFO: u32 = 0x0100_0000;
const INVALID_PARAMETER: u32 = 87;
const NOACCESS: u32 = 998;
const BUSY: u32 = 170;

type Registry = Arc<Mutex<Synchronization>>;

#[derive(Default)]
struct Synchronization {
    sections: HashMap<usize, Arc<Section>>,
    conditions: HashMap<usize, Arc<Condition>>,
    srw_locks: HashMap<usize, Arc<SrwLock>>,
    unhandled_filter: usize,
}

#[derive(Default)]
struct Condition {
    waiting: Mutex<VecDeque<Arc<Waiter>>>,
}

#[derive(Default)]
struct Waiter {
    notified: AtomicBool,
    ready: Condvar,
}

struct Section {
    state: Mutex<State>,
    available: Condvar,
}

struct State {
    owner: Option<ThreadId>,
    depth: u32,
    waiters: usize,
    live: bool,
}

#[derive(Default)]
struct SrwLock {
    state: Mutex<SrwState>,
    available: Condvar,
}

#[derive(Default)]
struct SrwState {
    writer: Option<ThreadId>,
    readers: Vec<ThreadId>,
    pending_writers: usize,
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum SrwMode {
    Exclusive,
    Shared,
}

thread_local! {
    static ACTIVE: RefCell<Option<Registry>> = const { RefCell::new(None) };
}

struct Restore(Option<Registry>);
impl Drop for Restore {
    fn drop(&mut self) {
        ACTIVE.with(|active| active.replace(self.0.take()));
    }
}

fn with_registry<T>(registry: Registry, run: impl FnOnce() -> T) -> T {
    let _restore = Restore(ACTIVE.with(|active| active.replace(Some(registry))));
    run()
}

pub fn scope<T>(run: impl FnOnce() -> T) -> T {
    with_registry(Registry::default(), run)
}

pub(super) fn attach_worker<T>(run: impl FnOnce() -> T + Send) -> Option<impl FnOnce() -> T + Send> {
    let process = registry()?;
    Some(move || with_registry(process, run))
}

fn registry() -> Option<Registry> {
    ACTIVE.with(|active| active.borrow().clone())
}

pub fn replace_unhandled_filter(callback: usize) -> Option<usize> {
    let registry = registry()?;
    let mut active = registry.lock().unwrap();
    Some(std::mem::replace(&mut active.unhandled_filter, callback))
}

pub fn unhandled_filter() -> Option<usize> {
    Some(registry()?.lock().unwrap().unhandled_filter)
}

fn section(address: usize) -> Option<Arc<Section>> {
    registry()?.lock().unwrap().sections.get(&address).cloned()
}

fn fail(code: u32) -> i32 {
    native_win32::set_last_error(code);
    0
}

extern "win64" fn initialize_ex(address: usize, spin: u32, flags: u32) -> i32 {
    if flags & !NO_DEBUG_INFO != 0 || address % 8 != 0 {
        return fail(INVALID_PARAMETER);
    }
    if !native_win32::writable(address, SECTION_SIZE) {
        return fail(NOACCESS);
    }
    let Some(registry) = registry() else {
        return fail(INVALID_PARAMETER);
    };
    let mut resources = registry.lock().unwrap();
    if resources.conditions.contains_key(&address) || resources.srw_locks.contains_key(&address) {
        return fail(INVALID_PARAMETER);
    }
    let entries = &mut resources.sections;
    if entries.contains_key(&address) {
        return fail(BUSY);
    }
    if entries.len() >= MAX_SECTIONS || entries.try_reserve(1).is_err() {
        return fail(8);
    }
    // The guest object has the AMD64 footprint and starts in the unlocked state.
    // Ownership and wait queues live in the host registry.
    unsafe {
        std::ptr::write_bytes(address as *mut u8, 0, SECTION_SIZE);
        std::ptr::write_unaligned((address + 8) as *mut i32, -1);
        std::ptr::write_unaligned((address + 32) as *mut usize, spin as usize);
    }
    entries.insert(
        address,
        Arc::new(Section {
            state: Mutex::new(State {
                owner: None,
                depth: 0,
                waiters: 0,
                live: true,
            }),
            available: Condvar::new(),
        }),
    );
    1
}

extern "win64" fn initialize(address: usize) {
    initialize_ex(address, 0, 0);
}

extern "win64" fn initialize_spin(address: usize, spin: u32) -> i32 {
    initialize_ex(address, spin, 0)
}

fn acquire(address: usize, blocking: bool) -> i32 {
    let Some(lock) = section(address) else {
        return fail(INVALID_PARAMETER);
    };
    let current = thread::current().id();
    let mut state = lock.state.lock().unwrap();
    while state.live && state.owner.is_some_and(|owner| owner != current) {
        if !blocking {
            return 0;
        }
        state.waiters += 1;
        state = lock.available.wait(state).unwrap();
        state.waiters -= 1;
    }
    if !state.live || state.depth == u32::MAX {
        return fail(INVALID_PARAMETER);
    }
    state.owner = Some(current);
    state.depth += 1;
    1
}

extern "win64" fn enter(address: usize) {
    acquire(address, true);
}

extern "win64" fn try_enter(address: usize) -> i32 {
    acquire(address, false)
}

extern "win64" fn leave(address: usize) {
    let Some(lock) = section(address) else {
        fail(INVALID_PARAMETER);
        return;
    };
    let mut state = lock.state.lock().unwrap();
    if !state.live || state.owner != Some(thread::current().id()) {
        fail(288); // ERROR_NOT_OWNER
        return;
    }
    state.depth -= 1;
    if state.depth == 0 {
        state.owner = None;
        lock.available.notify_one();
    }
}

extern "win64" fn delete(address: usize) {
    let Some(registry) = registry() else {
        fail(INVALID_PARAMETER);
        return;
    };
    let mut resources = registry.lock().unwrap();
    let entries = &mut resources.sections;
    let Some(lock) = entries.get(&address).cloned() else {
        fail(INVALID_PARAMETER);
        return;
    };
    let mut state = lock.state.lock().unwrap();
    if state.owner.is_some() || state.waiters != 0 {
        fail(BUSY);
        return;
    }
    state.live = false;
    entries.remove(&address);
}

fn condition(address: usize, initialize: bool) -> Option<Arc<Condition>> {
    let registry = registry()?;
    let mut resources = registry.lock().unwrap();
    if let Some(existing) = resources.conditions.get(&address) {
        return Some(existing.clone());
    }
    if address % 8 != 0
        || resources.sections.contains_key(&address)
        || resources.srw_locks.contains_key(&address)
        || !native_win32::writable(address, 8)
        || resources.conditions.len() >= MAX_SECTIONS
        || resources.conditions.try_reserve(1).is_err()
    {
        return None;
    }
    let field = address as *mut usize;
    if initialize {
        unsafe { field.write(0) };
    } else if unsafe { field.read() } != 0 {
        return None;
    }
    let condition = Arc::new(Condition::default());
    resources.conditions.insert(address, condition.clone());
    Some(condition)
}

extern "win64" fn initialize_condition(address: usize) {
    if condition(address, true).is_none() {
        fail(INVALID_PARAMETER);
    }
}

fn wait_condition(
    condition: &Condition,
    milliseconds: u32,
    depart: impl FnOnce(),
) -> Result<bool, u32> {
    let mut waiting = condition.waiting.lock().unwrap();
    if waiting.len() >= MAX_SECTIONS || waiting.try_reserve(1).is_err() {
        return Err(8);
    }
    let waiter = Arc::new(Waiter::default());
    waiting.push_back(waiter.clone());
    // Register while still owning the caller's lock to avoid a lost wakeup.
    depart();
    let pending = |_: &mut VecDeque<Arc<Waiter>>| !waiter.notified.load(Ordering::Relaxed);
    waiting = if milliseconds == u32::MAX {
        waiter.ready.wait_while(waiting, pending).unwrap()
    } else {
        waiter
            .ready
            .wait_timeout_while(waiting, Duration::from_millis(milliseconds.into()), pending)
            .unwrap()
            .0
    };
    let notified = waiter.notified.load(Ordering::Relaxed);
    if !notified {
        waiting.retain(|entry| !Arc::ptr_eq(entry, &waiter));
    }
    Ok(notified)
}

fn wake_result(notified: bool) -> i32 {
    if notified {
        1
    } else {
        fail(1460)
    } // ERROR_TIMEOUT.
}

extern "win64" fn sleep_condition(
    address: usize,
    section_address: usize,
    milliseconds: u32,
) -> i32 {
    let (Some(condition), Some(lock)) = (condition(address, false), section(section_address))
    else {
        return fail(INVALID_PARAMETER);
    };
    let mut state = lock.state.lock().unwrap();
    if !state.live || state.owner != Some(thread::current().id()) || state.depth != 1 {
        return fail(INVALID_PARAMETER);
    }
    let notified = wait_condition(&condition, milliseconds, || {
        state.waiters += 1;
        state.depth = 0;
        state.owner = None;
        drop(state);
        lock.available.notify_one();
    });
    let notified = match notified {
        Ok(value) => value,
        Err(code) => return fail(code),
    };
    let reacquired = acquire(section_address, true) != 0;
    lock.state.lock().unwrap().waiters -= 1;
    if reacquired {
        wake_result(notified)
    } else {
        0
    }
}

fn srw_lock(address: usize, initialize: bool) -> Option<Arc<SrwLock>> {
    let registry = registry()?;
    let mut resources = registry.lock().unwrap();
    if let Some(lock) = resources.srw_locks.get(&address) {
        return Some(lock.clone());
    }
    if address % 8 != 0
        || resources.sections.contains_key(&address)
        || resources.conditions.contains_key(&address)
        || !native_win32::writable(address, 8)
        || resources.srw_locks.len() >= MAX_SECTIONS
        || resources.srw_locks.try_reserve(1).is_err()
    {
        return None;
    }
    let field = address as *mut usize;
    if initialize {
        unsafe { field.write(0) };
    } else if unsafe { field.read() } != 0 {
        return None;
    }
    let lock = Arc::new(SrwLock::default());
    resources.srw_locks.insert(address, lock.clone());
    Some(lock)
}

impl SrwState {
    fn remove_owner(&mut self, mode: SrwMode, current: ThreadId) -> bool {
        if mode == SrwMode::Exclusive && self.writer == Some(current) {
            self.writer = None;
            true
        } else if mode == SrwMode::Shared {
            let Some(index) = self.readers.iter().position(|&id| id == current) else {
                return false;
            };
            self.readers.swap_remove(index);
            true
        } else {
            false
        }
    }
}

impl SrwLock {
    fn acquire(&self, mode: SrwMode, blocking: bool) -> bool {
        let current = thread::current().id();
        let mut state = self.state.lock().unwrap();
        if state.writer == Some(current) || state.readers.contains(&current) {
            return false;
        }
        let exclusive = mode == SrwMode::Exclusive;
        let contended = |state: &SrwState| {
            state.writer.is_some()
                || if exclusive {
                    !state.readers.is_empty()
                } else {
                    state.pending_writers != 0
                }
        };
        if contended(&state) && !blocking {
            return false;
        }
        state.pending_writers += usize::from(exclusive);
        state = self
            .available
            .wait_while(state, |state| contended(state))
            .unwrap();
        state.pending_writers -= usize::from(exclusive);
        if exclusive {
            state.writer = Some(current);
        } else {
            if state.readers.try_reserve(1).is_err() {
                fail(8);
                return false;
            }
            state.readers.push(current);
        }
        true
    }

    fn release(&self, mode: SrwMode) -> bool {
        let removed = self
            .state
            .lock()
            .unwrap()
            .remove_owner(mode, thread::current().id());
        if removed {
            self.available.notify_all();
        }
        removed
    }
}

extern "win64" fn init_srw(address: usize) {
    if srw_lock(address, true).is_none() {
        fail(INVALID_PARAMETER);
    }
}

fn use_srw(address: usize, action: impl FnOnce(&SrwLock) -> bool) -> bool {
    let Some(lock) = srw_lock(address, false) else {
        fail(INVALID_PARAMETER);
        return false;
    };
    action(&lock)
}

macro_rules! srw_exports {
    ($acquire:ident, $try_acquire:ident, $release:ident, $mode:ident) => {
        extern "win64" fn $acquire(address: usize) {
            if !use_srw(address, |lock| lock.acquire(SrwMode::$mode, true)) {
                fail(INVALID_PARAMETER);
            }
        }
        extern "win64" fn $try_acquire(address: usize) -> u8 {
            u8::from(use_srw(address, |lock| lock.acquire(SrwMode::$mode, false)))
        }
        extern "win64" fn $release(address: usize) {
            if !use_srw(address, |lock| lock.release(SrwMode::$mode)) {
                fail(288); // ERROR_NOT_OWNER.
            }
        }
    };
}

srw_exports!(
    acquire_exclusive,
    try_exclusive,
    release_exclusive,
    Exclusive
);
srw_exports!(acquire_shared, try_shared, release_shared, Shared);

extern "win64" fn sleep_srw(
    address: usize,
    lock_address: usize,
    milliseconds: u32,
    flags: u32,
) -> i32 {
    let mode = match flags {
        0 => SrwMode::Exclusive,
        1 => SrwMode::Shared,
        _ => return fail(INVALID_PARAMETER),
    };
    let (Some(lock), Some(condition)) = (srw_lock(lock_address, false), condition(address, false))
    else {
        return fail(INVALID_PARAMETER);
    };
    let current = thread::current().id();
    let mut state = lock.state.lock().unwrap();
    let owned = match mode {
        SrwMode::Exclusive => state.writer == Some(current),
        SrwMode::Shared => state.readers.contains(&current),
    };
    if !owned {
        return fail(INVALID_PARAMETER);
    }
    let notified = match wait_condition(&condition, milliseconds, || {
        state.remove_owner(mode, current);
        drop(state);
        lock.available.notify_all();
    }) {
        Ok(value) => value,
        Err(code) => return fail(code),
    };
    if lock.acquire(mode, true) {
        wake_result(notified)
    } else {
        0
    }
}

fn wake(address: usize, all: bool) {
    let Some(condition) = condition(address, false) else {
        fail(INVALID_PARAMETER);
        return;
    };
    let mut waiting = condition.waiting.lock().unwrap();
    while let Some(waiter) = waiting.pop_front() {
        waiter.notified.store(true, Ordering::Relaxed);
        waiter.ready.notify_one();
        if !all {
            break;
        }
    }
}

extern "win64" fn wake_one(address: usize) {
    wake(address, false);
}

extern "win64" fn wake_all(address: usize) {
    wake(address, true);
}

pub fn address(id: u32) -> usize {
    match id {
        73 => initialize as extern "win64" fn(usize) as usize,
        74 => initialize_spin as extern "win64" fn(usize, u32) -> i32 as usize,
        75 => initialize_ex as extern "win64" fn(usize, u32, u32) -> i32 as usize,
        76 => enter as extern "win64" fn(usize) as usize,
        77 => try_enter as extern "win64" fn(usize) -> i32 as usize,
        78 => leave as extern "win64" fn(usize) as usize,
        79 => delete as extern "win64" fn(usize) as usize,
        80 => initialize_condition as extern "win64" fn(usize) as usize,
        81 => sleep_condition as extern "win64" fn(usize, usize, u32) -> i32 as usize,
        82 => wake_one as extern "win64" fn(usize) as usize,
        83 => wake_all as extern "win64" fn(usize) as usize,
        111 => init_srw as extern "win64" fn(usize) as usize,
        112 => acquire_exclusive as extern "win64" fn(usize) as usize,
        113 => try_exclusive as extern "win64" fn(usize) -> u8 as usize,
        114 => release_exclusive as extern "win64" fn(usize) as usize,
        115 => acquire_shared as extern "win64" fn(usize) as usize,
        116 => try_shared as extern "win64" fn(usize) -> u8 as usize,
        117 => release_shared as extern "win64" fn(usize) as usize,
        118 => sleep_srw as extern "win64" fn(usize, usize, u32, u32) -> i32 as usize,
        _ => 0,
    }
}

pub fn probe() -> bool {
    use std::sync::mpsc::{channel, RecvTimeoutError};
    let mut data = [0u64; 5];
    let address = data.as_mut_ptr() as usize;
    scope(|| {
        if native_win32::with_writable(address, address + SECTION_SIZE, || {
            initialize_spin(address, 64)
        }) != 1
            || try_enter(address) != 1
            || try_enter(address) != 1
        {
            return false;
        }
        let attached = registry().unwrap();
        let (signal, result) = channel();
        let child = thread::spawn(move || {
            with_registry(attached, || {
                let contended = try_enter(address) == 0;
                let _ = signal.send(contended);
                enter(address);
                leave(address);
                let _ = signal.send(true);
            })
        });
        let attempted = result.recv_timeout(Duration::from_secs(2)) == Ok(true);
        leave(address);
        let still_held =
            result.recv_timeout(Duration::from_millis(30)) == Err(RecvTimeoutError::Timeout);
        leave(address);
        let acquired = result.recv_timeout(Duration::from_secs(2)) == Ok(true);
        let exited = acquired && child.join().is_ok();
        delete(address);
        attempted && still_held && exited && section(address).is_none()
    })
}

pub fn probe_condition() -> bool {
    use std::sync::mpsc::{channel, RecvTimeoutError};
    let mut data = [0u64; 6];
    let lock = data.as_mut_ptr() as usize;
    let cv = lock + SECTION_SIZE;
    scope(|| {
        native_win32::with_writable(lock, cv + 8, || {
            initialize(lock);
            initialize_condition(cv);
        });
        let attached = registry().unwrap();
        let (ready, arrivals) = channel();
        let (sent, results) = channel();
        let workers: Vec<_> = (0..2)
            .map(|_| {
                let (ready, sent, attached) = (ready.clone(), sent.clone(), attached.clone());
                thread::spawn(move || {
                    with_registry(attached, || {
                        enter(lock);
                        let _ = ready.send(());
                        let woke = sleep_condition(cv, lock, 1500) == 1;
                        let owned = section(lock).unwrap().state.lock().unwrap().owner
                            == Some(thread::current().id());
                        leave(lock);
                        let _ = sent.send(woke && owned);
                    })
                })
            })
            .collect();
        let timeout = Duration::from_secs(2);
        let both_ready = (0..2).all(|_| arrivals.recv_timeout(timeout).is_ok());
        enter(lock);
        wake_one(cv);
        leave(lock);
        let one_woke = results.recv_timeout(timeout) == Ok(true);
        let one_waits =
            results.recv_timeout(Duration::from_millis(30)) == Err(RecvTimeoutError::Timeout);
        wake_all(cv);
        let other_woke = results.recv_timeout(timeout) == Ok(true);
        let completed = workers
            .into_iter()
            .map(thread::JoinHandle::join)
            .all(|result| result.is_ok());
        delete(lock);
        both_ready && one_woke && one_waits && other_woke && completed
    })
}

#[cfg(test)]
mod srw_tests {
    use super::*;
    use std::sync::mpsc::channel;

    #[test]
    fn shared_readers_coexist_and_sleep_releases_then_reacquires() {
        let mut objects = [0usize; 2];
        let lock = objects.as_mut_ptr() as usize;
        let cond = lock + 8;
        scope(|| {
            native_win32::with_writable(lock, cond + 8, || {
                acquire_shared(lock);
                let attached = registry().unwrap();
                let reader = thread::spawn(move || {
                    with_registry(attached, || {
                        assert_eq!(try_shared(lock), 1);
                        assert_eq!(try_exclusive(lock), 0);
                        release_shared(lock);
                    })
                });
                reader.join().unwrap();

                let attached = registry().unwrap();
                let (send, receive) = channel();
                let waker = thread::spawn(move || {
                    with_registry(attached, || {
                        send.send(()).unwrap();
                        acquire_exclusive(lock);
                        wake_one(cond);
                        release_exclusive(lock);
                    })
                });
                // Create the condition before waking. The main reader still owns
                // the lock when the writer begins to wait.
                initialize_condition(cond);
                receive.recv_timeout(Duration::from_secs(5)).unwrap();
                let result = sleep_srw(cond, lock, 5000, 1);
                let restored = srw_lock(lock, false)
                    .unwrap()
                    .state
                    .lock()
                    .unwrap()
                    .readers
                    .contains(&thread::current().id());
                release_shared(lock);
                waker.join().unwrap();
                assert_eq!(result, 1);
                assert!(restored);
                assert_eq!(try_exclusive(lock), 1);
                release_exclusive(lock);
            })
        });
    }
}
