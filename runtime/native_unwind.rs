//! Scoped lookup of the AMD64 PE runtime-function table.
use std::cell::Cell;
use std::mem::{align_of, size_of};

use super::native_win32;

const ENTRY_SIZE: usize = size_of::<RuntimeFunction>();
const MAX_ENTRIES: usize = 1_048_576;

#[repr(C)]
struct RuntimeFunction {
    begin: u32,
    end: u32,
    unwind: u32,
}

#[derive(Clone, Copy)]
struct FunctionTable {
    image_base: usize,
    address: usize,
    count: usize,
}

thread_local! {
    static ACTIVE: Cell<Option<FunctionTable>> = const { Cell::new(None) };
}

struct Restore(Option<FunctionTable>);

impl Drop for Restore {
    fn drop(&mut self) {
        ACTIVE.with(|active| active.set(self.0));
    }
}

impl FunctionTable {
    unsafe fn entries(&self) -> &[RuntimeFunction] {
        unsafe { std::slice::from_raw_parts(self.address as *const RuntimeFunction, self.count) }
    }
}

/// The caller controls a live read-only table with count AMD64 records.
pub unsafe fn with_table(
    image_base: usize,
    image_size: usize,
    address: usize,
    count: usize,
    run: impl FnOnce() -> u32,
) -> u32 {
    let Some(image_end) = image_base.checked_add(image_size) else {
        return 0x8007_0057;
    };
    if !(1..=MAX_ENTRIES).contains(&count)
        || address % align_of::<RuntimeFunction>() != 0
        || address < image_base
        || address
            .checked_add(count * ENTRY_SIZE)
            .is_none_or(|end| end > image_end)
    {
        return 0x8007_0057;
    }
    let table = FunctionTable {
        image_base,
        address,
        count,
    };
    let mut previous_end = 0;
    for entry in unsafe { table.entries() } {
        if entry.begin < previous_end
            || entry.begin >= entry.end
            || entry.end as usize > image_size
            || entry.unwind == 0
            || entry.unwind as usize > image_size.saturating_sub(4)
        {
            return 0x8007_0057;
        }
        previous_end = entry.end;
    }
    let _restore = Restore(ACTIVE.with(|active| active.replace(Some(table))));
    run()
}

extern "win64" fn lookup(pc: usize, out_image_base: usize, history: usize) -> usize {
    if history != 0 {
        native_win32::set_last_error(50);
        return 0;
    }
    if !native_win32::writable(out_image_base, 8) {
        native_win32::set_last_error(998);
        return 0;
    }
    let Some(table) = ACTIVE.with(Cell::get) else {
        native_win32::set_last_error(50);
        return 0;
    };
    let entries = unsafe { table.entries() };
    let Some(offset) = pc
        .checked_sub(table.image_base)
        .and_then(|offset| u32::try_from(offset).ok())
    else {
        return 0;
    };
    let boundary = entries.partition_point(|entry| entry.begin <= offset);
    if boundary == 0 || offset >= entries[boundary - 1].end {
        return 0;
    }
    unsafe { std::ptr::write_unaligned(out_image_base as *mut usize, table.image_base) };
    table.address + (boundary - 1) * ENTRY_SIZE
}

pub fn address() -> usize {
    lookup as extern "win64" fn(usize, usize, usize) -> usize as usize
}
