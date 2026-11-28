//! Private virtual address ranges owned by a native PE invocation.
use std::{cell::RefCell, collections::BTreeMap, ops::Range};

use super::native_win32::set_last_error;

const PAGE: usize = 4096;
const GRANULARITY: usize = 65536;
const MAX_BYTES: usize = 64 * 1024 * 1024;
const MAX_REGIONS: usize = 256;
const MEM_COMMIT: u32 = 0x1000;
const MEM_RESERVE: u32 = 0x2000;
const MEM_DECOMMIT: u32 = 0x4000;
const MEM_RELEASE: u32 = 0x8000;
const PAGE_READWRITE: u32 = 4;
const MEM_PRIVATE: u32 = 0x20000;
const INVALID_PARAMETER: u32 = 87;
const INVALID_ADDRESS: u32 = 487;
const NOT_SUPPORTED: u32 = 50;
const NOT_ENOUGH_MEMORY: u32 = 8;

struct Reservation {
    mapping: usize,
    mapping_size: usize,
    committed: Box<[bool]>,
}

impl Drop for Reservation {
    fn drop(&mut self) {
        if self.mapping != 0 {
            host::release(self.mapping, self.mapping_size);
        }
    }
}

#[derive(Default)]
struct VirtualMemory {
    regions: BTreeMap<usize, Reservation>,
    reserved: usize,
}

thread_local! {
    static ACTIVE: RefCell<Option<VirtualMemory>> = const { RefCell::new(None) };
}

struct Restore(Option<VirtualMemory>);

impl Drop for Restore {
    fn drop(&mut self) {
        ACTIVE.with(|state| state.replace(self.0.take()));
    }
}

pub fn scope<T>(run: impl FnOnce() -> T) -> T {
    let _restore = Restore(ACTIVE.with(|state| state.replace(Some(VirtualMemory::default()))));
    run()
}

impl VirtualMemory {
    fn reserve(&mut self, size: usize, commit: bool) -> Result<usize, u32> {
        let size = size.checked_add(PAGE - 1).ok_or(NOT_ENOUGH_MEMORY)? & !(PAGE - 1);
        if size > MAX_BYTES - self.reserved || self.regions.len() >= MAX_REGIONS {
            return Err(NOT_ENOUGH_MEMORY);
        }
        let mut region = Reservation {
            mapping: 0,
            mapping_size: 0,
            committed: vec![false; size / PAGE].into_boxed_slice(),
        };
        let (base, mapping, mapping_size) = host::reserve(size).ok_or(NOT_ENOUGH_MEMORY)?;
        region.mapping = mapping;
        region.mapping_size = mapping_size;
        if commit {
            if !host::commit(base, size) {
                return Err(NOT_ENOUGH_MEMORY);
            }
            region.committed.fill(true);
        }
        self.regions.insert(base, region);
        self.reserved += size;
        Ok(base)
    }

    fn pages(
        base: usize,
        region: &Reservation,
        address: usize,
        size: usize,
    ) -> Option<Range<usize>> {
        let offset = address.checked_sub(base)?;
        let end = offset.checked_add(size)?.checked_add(PAGE - 1)? / PAGE;
        (end <= region.committed.len() && offset / PAGE < end).then_some(offset / PAGE..end)
    }

    fn change(&mut self, address: usize, size: usize, commit: bool) -> Result<usize, u32> {
        let (&base, region) = self
            .regions
            .range_mut(..=address)
            .next_back()
            .ok_or(INVALID_ADDRESS)?;
        let pages = if size == 0 && !commit && address == base {
            0..region.committed.len()
        } else {
            if size == 0 {
                return Err(INVALID_PARAMETER);
            }
            Self::pages(base, region, address, size).ok_or(INVALID_ADDRESS)?
        };
        let aligned = base + pages.start * PAGE;
        let length = pages.len() * PAGE;
        let changed = if commit {
            host::commit(aligned, length)
        } else {
            host::decommit(aligned, length)
        };
        if !changed {
            return Err(NOT_ENOUGH_MEMORY);
        }
        region.committed[pages].fill(commit);
        Ok(aligned)
    }

    fn query(&self, address: usize) -> Result<MemoryInfo, u32> {
        let (&base, region) = self
            .regions
            .range(..=address)
            .next_back()
            .ok_or(INVALID_ADDRESS)?;
        let page = (address - base) / PAGE;
        let states = region
            .committed
            .get(page..)
            .filter(|states| !states.is_empty())
            .ok_or(INVALID_ADDRESS)?;
        let committed = states[0];
        let count = states
            .iter()
            .take_while(|&&state| state == committed)
            .count();
        Ok(MemoryInfo {
            base: base + page * PAGE,
            allocation: base,
            allocation_protect: PAGE_READWRITE,
            partition_and_padding: 0,
            region_size: count * PAGE,
            state: if committed { MEM_COMMIT } else { MEM_RESERVE },
            protect: if committed { PAGE_READWRITE } else { 0 },
            kind: MEM_PRIVATE,
            padding: 0,
        })
    }

    fn release(&mut self, address: usize) -> Result<(), u32> {
        let region = self.regions.get_mut(&address).ok_or(INVALID_ADDRESS)?;
        if !host::release(region.mapping, region.mapping_size) {
            return Err(INVALID_ADDRESS);
        }
        region.mapping = 0;
        self.reserved -= region.committed.len() * PAGE;
        self.regions.remove(&address);
        Ok(())
    }
}

fn with_state<T>(run: impl FnOnce(&mut VirtualMemory) -> Result<T, u32>) -> Result<T, u32> {
    ACTIVE.with(|state| run(state.borrow_mut().as_mut().ok_or(INVALID_PARAMETER)?))
}

extern "win64" fn virtual_alloc(address: usize, size: usize, flags: u32, protection: u32) -> usize {
    let result = if size == 0 {
        Err(INVALID_PARAMETER)
    } else if protection != PAGE_READWRITE || flags & !(MEM_COMMIT | MEM_RESERVE) != 0 {
        Err(NOT_SUPPORTED)
    } else if flags & MEM_RESERVE != 0 || address == 0 && flags == MEM_COMMIT {
        if address != 0 {
            Err(NOT_SUPPORTED)
        } else {
            with_state(|memory| memory.reserve(size, flags & MEM_COMMIT != 0))
        }
    } else if flags == MEM_COMMIT {
        with_state(|memory| memory.change(address, size, true))
    } else {
        Err(INVALID_PARAMETER)
    };
    result.unwrap_or_else(|code| {
        set_last_error(code);
        0
    })
}

extern "win64" fn virtual_free(address: usize, size: usize, flags: u32) -> i32 {
    let result = match flags {
        MEM_RELEASE if size == 0 => with_state(|memory| memory.release(address)),
        MEM_DECOMMIT => with_state(|memory| memory.change(address, size, false).map(|_| ())),
        _ => Err(INVALID_PARAMETER),
    };
    match result {
        Ok(()) => 1,
        Err(error) => {
            set_last_error(error);
            0
        }
    }
}

#[repr(C)]
struct MemoryInfo {
    base: usize,
    allocation: usize,
    allocation_protect: u32,
    partition_and_padding: u32,
    region_size: usize,
    state: u32,
    protect: u32,
    kind: u32,
    padding: u32,
}

const _: () = {
    assert!(std::mem::size_of::<MemoryInfo>() == 48);
    assert!(std::mem::offset_of!(MemoryInfo, region_size) == 24);
};

extern "win64" fn virtual_query_ex(
    process: usize,
    address: usize,
    out: usize,
    size: usize,
) -> usize {
    let needed = std::mem::size_of::<MemoryInfo>();
    let result = if process != usize::MAX {
        Err(6) // ERROR_INVALID_HANDLE
    } else if size < needed {
        Err(INVALID_PARAMETER)
    } else if !super::native_win32::writable(out, needed) {
        Err(998) // ERROR_NOACCESS
    } else {
        with_state(|memory| memory.query(address))
    };
    match result {
        Ok(info) => {
            unsafe { std::ptr::write_unaligned(out as *mut MemoryInfo, info) };
            needed
        }
        Err(error) => {
            set_last_error(error);
            0
        }
    }
}

pub fn writable(address: usize, size: usize) -> bool {
    if size == 0 {
        return false;
    }
    ACTIVE.with(|state| {
        let state = state.borrow();
        let Some((&base, region)) = state
            .as_ref()
            .and_then(|s| s.regions.range(..=address).next_back())
        else {
            return false;
        };
        VirtualMemory::pages(base, region, address, size)
            .is_some_and(|pages| region.committed[pages].iter().all(|&page| page))
    })
}

pub fn address(id: u32) -> usize {
    match id {
        24 => virtual_alloc as extern "win64" fn(usize, usize, u32, u32) -> usize as usize,
        25 => virtual_free as extern "win64" fn(usize, usize, u32) -> i32 as usize,
        28 => virtual_query_ex as extern "win64" fn(usize, usize, usize, usize) -> usize as usize,
        _ => 0,
    }
}

#[cfg(windows)]
mod host {
    use super::*;

    #[link(name = "kernel32")]
    extern "system" {
        fn VirtualAlloc(address: usize, size: usize, flags: u32, protection: u32) -> usize;
        fn VirtualFree(address: usize, size: usize, flags: u32) -> i32;
    }

    pub fn reserve(size: usize) -> Option<(usize, usize, usize)> {
        let address = unsafe { VirtualAlloc(0, size, MEM_RESERVE, PAGE_READWRITE) };
        if address == 0 {
            return None;
        }
        if address % GRANULARITY != 0 {
            release(address, size);
            return None;
        }
        Some((address, address, size))
    }

    pub fn commit(address: usize, size: usize) -> bool {
        unsafe { VirtualAlloc(address, size, MEM_COMMIT, PAGE_READWRITE) == address }
    }

    pub fn decommit(address: usize, size: usize) -> bool {
        unsafe { VirtualFree(address, size, MEM_DECOMMIT) != 0 }
    }

    pub fn release(address: usize, _: usize) -> bool {
        unsafe { VirtualFree(address, 0, MEM_RELEASE) != 0 }
    }
}

#[cfg(target_os = "linux")]
mod host {
    use super::GRANULARITY;

    const PRIVATE_ANONYMOUS: i32 = 0x22;
    const MAP_FIXED: i32 = 0x10;
    const PROT_NONE: i32 = 0;
    const PROT_READ_WRITE: i32 = 3;

    extern "C" {
        fn mmap(address: usize, size: usize, prot: i32, flags: i32, fd: i32, offset: i64) -> usize;
        fn mprotect(address: usize, size: usize, prot: i32) -> i32;
        fn munmap(address: usize, size: usize) -> i32;
    }

    pub fn reserve(size: usize) -> Option<(usize, usize, usize)> {
        let extended = size + GRANULARITY;
        let address = unsafe { mmap(0, extended, PROT_NONE, PRIVATE_ANONYMOUS, -1, 0) };
        if address == usize::MAX {
            return None;
        }
        let base = address.next_multiple_of(GRANULARITY);
        Some((base, address, extended))
    }

    pub fn commit(address: usize, size: usize) -> bool {
        unsafe { mprotect(address, size, PROT_READ_WRITE) == 0 }
    }

    pub fn decommit(address: usize, size: usize) -> bool {
        // Callers verify the entire span belongs to an owned reservation.
        unsafe {
            mmap(
                address,
                size,
                PROT_NONE,
                PRIVATE_ANONYMOUS | MAP_FIXED,
                -1,
                0,
            ) == address
        }
    }

    pub fn release(address: usize, size: usize) -> bool {
        unsafe { munmap(address, size) == 0 }
    }
}
