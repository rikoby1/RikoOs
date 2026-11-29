//! Scoped lookup of the AMD64 PE runtime-function table.
use std::cell::RefCell;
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
    image_end: usize,
    address: usize,
    count: usize,
}

thread_local! {
    static ACTIVE: RefCell<Vec<FunctionTable>> = const { RefCell::new(Vec::new()) };
}

struct Restore(Vec<FunctionTable>);

impl Drop for Restore {
    fn drop(&mut self) {
        ACTIVE.with(|active| active.replace(std::mem::take(&mut self.0)));
    }
}

impl FunctionTable {
    unsafe fn entries(&self) -> &[RuntimeFunction] {
        unsafe { std::slice::from_raw_parts(self.address as *const RuntimeFunction, self.count) }
    }
}

/// # Safety
/// Each nonempty table is aligned and readable for count AMD64 records.
unsafe fn make_table(
    image_base: usize,
    image_size: usize,
    address: usize,
    count: usize,
) -> Option<FunctionTable> {
    let image_end = image_base.checked_add(image_size)?;
    if image_base == 0 || image_size == 0 || count > MAX_ENTRIES {
        return None;
    }
    let table = FunctionTable {
        image_base,
        image_end,
        address,
        count,
    };
    if count == 0 {
        return Some(table);
    }
    if address % align_of::<RuntimeFunction>() != 0
        || address < image_base
        || address.checked_add(count * ENTRY_SIZE)? > image_end
    {
        return None;
    }
    let mut previous_end = 0;
    for entry in unsafe { table.entries() } {
        if entry.begin < previous_end
            || entry.begin >= entry.end
            || entry.end as usize > image_size
            || entry.unwind == 0
            || entry.unwind as usize > image_size.saturating_sub(4)
        {
            return None;
        }
        previous_end = entry.end;
    }
    Some(table)
}

/// # Safety
/// Each tuple describes an owned mapped image and live read-only table.
pub unsafe fn with_tables(
    images: &[(usize, usize, usize, usize)],
    run: impl FnOnce() -> u32,
) -> u32 {
    if images.is_empty() || images.len() > 65 {
        return 0x8007_0057;
    }
    let mut tables = Vec::with_capacity(images.len());
    for &(base, size, address, count) in images {
        let Some(table) = (unsafe { make_table(base, size, address, count) }) else {
            return 0x8007_0057;
        };
        tables.push(table);
    }
    tables.sort_unstable_by_key(|table| table.image_base);
    if tables
        .windows(2)
        .any(|pair| pair[0].image_end > pair[1].image_base)
    {
        return 0x8007_0057;
    }
    let _restore = Restore(ACTIVE.with(|active| active.replace(tables)));
    run()
}

fn module_for(pc: usize) -> Option<FunctionTable> {
    ACTIVE.with(|active| {
        let tables = active.borrow();
        let next = tables.partition_point(|table| table.image_base <= pc);
        tables
            .get(next.checked_sub(1)?)
            .copied()
            .filter(|table| pc < table.image_end)
    })
}

extern "win64" fn pc_to_file_header(pc: usize, out_image_base: usize) -> usize {
    if !native_win32::writable(out_image_base, 8) {
        native_win32::set_last_error(998);
        return 0;
    }
    let base = module_for(pc).map_or(0, |table| table.image_base);
    unsafe { std::ptr::write_unaligned(out_image_base as *mut usize, base) };
    base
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
    let Some(table) = module_for(pc).filter(|table| table.count != 0) else {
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

#[repr(C)]
pub struct HandlerInput {
    pub image_base: usize,
    pub image_size: usize,
    pub code_begin: usize,
    pub code_end: usize,
    pub handler: usize,
    pub handler_data: usize,
    pub function_entry: usize,
    pub control_pc: usize,
    pub frame: usize,
    pub code: u32,
    pub flags: u32,
    pub argument_count: u32,
    pub arguments: [usize; 15],
}

#[repr(C)]
struct ExceptionRecord {
    code: u32,
    flags: u32,
    nested: usize,
    address: usize,
    argument_count: u32,
    padding: u32,
    arguments: [usize; 15],
}

#[repr(C, align(16))]
struct Context {
    bytes: [u8; 1232],
}

#[repr(C)]
struct DispatcherContext {
    control_pc: usize,
    image_base: usize,
    function_entry: usize,
    establisher_frame: usize,
    target_pc: usize,
    context: *mut Context,
    handler: usize,
    handler_data: usize,
    history_table: usize,
    scope_index: u32,
    padding: u32,
}

const _: () = {
    assert!(size_of::<ExceptionRecord>() == 152);
    assert!(size_of::<DispatcherContext>() == 80);
};

/// # Safety
/// This is an invocation boundary for sealed synthetic code. A caller must
/// validate the handler entry and all referenced mapped data before calling.
pub unsafe fn call_handler_fixture(input: &HandlerInput) -> u32 {
    const INVALID: u32 = 0x8007_0057;
    const BAD_DISPOSITION: u32 = 0xc000_0026;
    const NONCONTINUABLE: u32 = 0xc000_0025;
    let Some(image_end) = input.image_base.checked_add(input.image_size) else {
        return INVALID;
    };
    let image = input.image_base..image_end;
    let code = input.code_begin..input.code_end;
    if !image.contains(&input.code_begin)
        || input.code_end > image_end
        || !code.contains(&input.handler)
        || !code.contains(&input.control_pc)
        || !image.contains(&input.handler_data)
        || input.function_entry < image.start
        || input
            .function_entry
            .checked_add(ENTRY_SIZE)
            .is_none_or(|end| end > image.end)
        || input.frame == 0
        || input.flags & !3 != 0
        || input.argument_count as usize > input.arguments.len()
    {
        return INVALID;
    }

    let mut record = ExceptionRecord {
        code: input.code,
        flags: input.flags,
        nested: 0,
        address: input.control_pc,
        argument_count: input.argument_count,
        padding: 0,
        arguments: [0; 15],
    };
    let count = input.argument_count as usize;
    record.arguments[..count].copy_from_slice(&input.arguments[..count]);
    let mut context = Context { bytes: [0; 1232] };
    context.bytes[48..52].copy_from_slice(&0x0010_0001u32.to_le_bytes()); // CONTEXT_CONTROL
    context.bytes[152..160].copy_from_slice(&input.frame.to_le_bytes()); // RSP
    context.bytes[248..256].copy_from_slice(&input.control_pc.to_le_bytes()); // RIP
    let mut dispatcher = DispatcherContext {
        control_pc: input.control_pc,
        image_base: input.image_base,
        function_entry: input.function_entry,
        establisher_frame: input.frame,
        target_pc: 0,
        context: &mut context,
        handler: input.handler,
        handler_data: input.handler_data,
        history_table: 0,
        scope_index: 0,
        padding: 0,
    };
    let handler: unsafe extern "win64" fn(
        *mut ExceptionRecord,
        usize,
        *mut Context,
        *mut DispatcherContext,
    ) -> u32 = unsafe { std::mem::transmute(input.handler) };
    let result = unsafe { handler(&mut record, input.frame, &mut context, &mut dispatcher) };
    match result {
        1 => 1, // ExceptionContinueSearch.
        0 if input.flags & 2 != 0 => BAD_DISPOSITION,
        0 if input.flags & 1 != 0 => NONCONTINUABLE,
        0 => 0, // ExceptionContinueExecution. This fixture never resumes a host frame.
        _ => BAD_DISPOSITION,
    }
}

pub fn address(id: u32) -> usize {
    match id {
        37 => lookup as extern "win64" fn(usize, usize, usize) -> usize as usize,
        119 => pc_to_file_header as extern "win64" fn(usize, usize) -> usize as usize,
        _ => 0,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn finds_distinct_owned_images_and_rejects_overlap() {
        let mut output = 0usize;
        let out = &mut output as *mut usize as usize;
        let registered = [(0x7000, 0x1000, 0, 0), (0x1000, 0x2000, 0, 0)];
        let result = unsafe {
            with_tables(&registered, || {
                native_win32::with_writable(out, out + 8, || {
                    assert_eq!(pc_to_file_header(0x2fff, out), 0x1000);
                    assert_eq!(pc_to_file_header(0x7400, out), 0x7000);
                    assert_eq!(pc_to_file_header(0x8000, out), 0);
                    assert_eq!(pc_to_file_header(0x4000, out), 0);
                    0
                })
            })
        };
        assert_eq!(result, 0);
        assert_eq!(output, 0);
        assert!(module_for(0x1000).is_none());
        let overlap = [(0x1000, 0x2000, 0, 0), (0x2900, 0x1000, 0, 0)];
        assert_eq!(
            unsafe { with_tables(&overlap, || panic!("overlap must not execute")) },
            0x8007_0057
        );
    }
}
