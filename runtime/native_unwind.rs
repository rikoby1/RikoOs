//! Scoped lookup of the AMD64 PE runtime-function table.
use std::cell::{Cell, RefCell};
use std::mem::{align_of, size_of};

use super::native_win32;

std::arch::global_asm!(include_str!("capture_context_amd64.s"));

extern "win64" {
    fn riko_capture_guest_context(context: *mut Context);
}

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
    static STACK_CEILING: Cell<usize> = const { Cell::new(0) };
    static FILTER_ACTIVE: Cell<bool> = const { Cell::new(false) };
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

pub fn with_stack_boundary(ceiling: usize, run: impl FnOnce() -> u32) -> u32 {
    struct RestoreStack(usize);
    impl Drop for RestoreStack {
        fn drop(&mut self) {
            STACK_CEILING.with(|active| active.set(self.0));
        }
    }
    let _restore = RestoreStack(STACK_CEILING.with(|active| active.replace(ceiling)));
    run()
}

/// The output must be a host-owned, writable, non-overlapping buffer.
/// Only the current worker can copy its active stack, synchronously.
pub unsafe fn copy_stack(rsp: usize, output: *mut u8, length: usize) -> u32 {
    let ceiling = STACK_CEILING.with(Cell::get);
    let current: usize;
    unsafe { std::arch::asm!("mov {}, rsp", out(reg) current, options(nomem, nostack, preserves_flags)) };
    if output.is_null() || !(8..=64 * 1024).contains(&length)
        || rsp < current || rsp.checked_add(length).is_none_or(|end| end > ceiling)
    {
        return 0x8007_0057;
    }
    unsafe { std::ptr::copy_nonoverlapping(rsp as *const u8, output, length) };
    0
}

pub unsafe fn snapshot_live_stack(rsp: usize, output: *mut u8, capacity: usize) -> usize {
    let ceiling = STACK_CEILING.with(Cell::get);
    let length = ceiling.saturating_sub(rsp).min(capacity).min(64 * 1024);
    if unsafe { copy_stack(rsp, output, length) } == 0 { length } else { 0 }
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

fn function_for(pc: usize) -> Option<(FunctionTable, usize)> {
    let table = module_for(pc).filter(|table| table.count != 0)?;
    let entries = unsafe { table.entries() };
    let offset = u32::try_from(pc - table.image_base).ok()?;
    let index = entries.partition_point(|entry| entry.begin <= offset).checked_sub(1)?;
    (offset < entries[index].end).then_some((table, table.address + index * ENTRY_SIZE))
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
    let Some((table, function)) = function_for(pc) else {
        return 0;
    };
    unsafe { std::ptr::write_unaligned(out_image_base as *mut usize, table.image_base) };
    function
}

extern "win64" fn virtual_unwind(
    handler_type: u32,
    image_base: usize,
    control_pc: usize,
    function: usize,
    context: usize,
    handler_data: usize,
    establisher: usize,
    context_pointers: usize,
) -> usize {
    const POINTER_TABLE_SIZE: usize = 32 * size_of::<usize>();
    if handler_type > 2 {
        native_win32::set_last_error(50);
        return 0;
    }
    if context % 16 != 0
        || !native_win32::writable(context, size_of::<Context>())
        || !native_win32::writable(handler_data, 8)
        || !native_win32::writable(establisher, 8)
        || (context_pointers != 0
            && (context_pointers % 8 != 0 || !native_win32::writable(context_pointers, POINTER_TABLE_SIZE)))
    {
        native_win32::set_last_error(998);
        return 0;
    }
    let outputs = [(context, size_of::<Context>()), (handler_data, 8), (establisher, 8),
                   (context_pointers, POINTER_TABLE_SIZE)];
    if outputs.iter().enumerate().any(|(i, &(start, size))| {
        start != 0 && outputs[..i].iter().any(|&(other, len)| start < other + len && other < start + size)
    }) {
        native_win32::set_last_error(87);
        return 0;
    }
    if !function_for(control_pc).is_some_and(|(table, entry)| {
        table.image_base == image_base && entry == function
    }) {
        native_win32::set_last_error(87);
        return 0;
    }
    super::native_host::invoke(
        173,
        &[handler_type.into(), image_base as u64, control_pc as u64, function as u64,
          context as u64, handler_data as u64, establisher as u64, context_pointers as u64],
        0,
    ) as usize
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
    pub exception_context: *const Context,
    pub frame_context: *const Context,
    pub target_pc: usize,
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

#[repr(C)]
struct ExceptionPointers {
    record: *mut ExceptionRecord,
    context: *mut Context,
}

#[repr(C, align(16))]
#[derive(Clone)]
pub struct Context {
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

extern "win64" fn scoped_unhandled_exception_filter(pointers: usize) -> i32 {
    const SEARCH: i32 = 0;
    const NOACCESS: u32 = 998;
    const INVALID: u32 = 87;
    const UNSUPPORTED: u32 = 50;
    let fail = |code| {
        native_win32::set_last_error(code);
        SEARCH
    };
    if pointers % 8 != 0 || !native_win32::writable(pointers, size_of::<ExceptionPointers>()) {
        return fail(NOACCESS);
    }
    let inputs = unsafe { &*(pointers as *const ExceptionPointers) };
    let record = inputs.record as usize;
    let context = inputs.context as usize;
    if record % 8 != 0 || context % 16 != 0
        || !native_win32::writable(record, size_of::<ExceptionRecord>())
        || !native_win32::writable(context, size_of::<Context>())
    {
        return fail(NOACCESS);
    }
    let spans = [(pointers, size_of::<ExceptionPointers>()), (record, size_of::<ExceptionRecord>()),
                 (context, size_of::<Context>())];
    if spans.iter().enumerate().any(|(i, &(start, size))| {
        spans[..i].iter().any(|&(other, len)| start < other + len && other < start + size)
    }) {
        return fail(INVALID);
    }
    let noncontinuable;
    {
        let record = unsafe { &*inputs.record };
        let context = unsafe { &*inputs.context };
        let context_flags = u32::from_le_bytes(context.bytes[48..52].try_into().unwrap());
        if record.nested != 0 || record.argument_count > 15 || record.flags & !1 != 0
            || record.address == 0 || context_flags & 0x0010_0001 != 0x0010_0001
            || context.bytes[248..256] == [0; 8] || context.bytes[152..160] == [0; 8]
        {
            return fail(INVALID);
        }
        noncontinuable = record.flags & 1 != 0;
    }
    let Some(handler) = super::native_sync::unhandled_filter() else {
        return fail(UNSUPPORTED);
    };
    if !super::native_crt::owned_callback(handler) {
        return fail(UNSUPPORTED);
    }
    if FILTER_ACTIVE.with(|active| active.replace(true)) {
        return fail(UNSUPPORTED);
    }
    struct RestoreFilter;
    impl Drop for RestoreFilter {
        fn drop(&mut self) {
            FILTER_ACTIVE.with(|active| active.set(false));
        }
    }
    let _restore = RestoreFilter;
    let filter: extern "win64" fn(usize) -> i32 = unsafe { std::mem::transmute(handler) };
    let disposition = filter(pointers);
    match disposition {
        -1 if !noncontinuable => -1,
        0 | 1 => disposition,
        _ => fail(INVALID),
    }
}

/// # Safety
/// This is an invocation boundary for sealed synthetic code. A caller must
/// validate code and metadata targets. Both context pointers must be readable
/// for a complete CONTEXT and naturally aligned for its layout.
pub unsafe fn call_handler_fixture(input: &HandlerInput) -> u32 {
    const INVALID: u32 = 0x8007_0057;
    const BAD_DISPOSITION: u32 = 0xc000_0026;
    const NONCONTINUABLE: u32 = 0xc000_0025;
    const UNWINDING: u32 = 2;
    const EXIT_UNWIND: u32 = 4;
    const TARGET_UNWIND: u32 = 0x20;
    let unwind = input.flags & UNWINDING != 0;
    let exit = input.flags & EXIT_UNWIND != 0;
    let target = input.flags & TARGET_UNWIND != 0;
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
        || input.flags & !(1 | UNWINDING | EXIT_UNWIND | TARGET_UNWIND) != 0
        || ((exit || target) && !unwind)
        || (target && input.target_pc == 0)
        || (input.target_pc != 0 && (!unwind || exit || !code.contains(&input.target_pc)))
        || input.argument_count as usize > input.arguments.len()
    {
        return INVALID;
    }

    if input.exception_context.align_offset(16) != 0 || input.frame_context.align_offset(16) != 0 {
        return INVALID;
    }
    let (Some(exception), Some(current)) = (unsafe { input.exception_context.as_ref() },
                                             unsafe { input.frame_context.as_ref() }) else {
        return INVALID;
    };
    let address = |ctx: &Context| usize::from_le_bytes(ctx.bytes[248..256].try_into().unwrap());
    let valid = |ctx: &Context| {
        let flags = u32::from_le_bytes(ctx.bytes[48..52].try_into().unwrap());
        flags & 0x0010_0001 == 0x0010_0001
            && address(ctx) != 0
            && ctx.bytes[152..160] != [0; 8]
    };
    if !valid(exception) || !valid(current) || address(current) != input.control_pc {
        return INVALID;
    }

    let mut record = ExceptionRecord {
        code: input.code,
        flags: input.flags,
        nested: 0,
        address: address(exception),
        argument_count: input.argument_count,
        padding: 0,
        arguments: [0; 15],
    };
    let count = input.argument_count as usize;
    record.arguments[..count].copy_from_slice(&input.arguments[..count]);
    let mut exception_context = exception.clone();
    let mut frame_context = current.clone();
    let dispatcher_context = std::ptr::addr_of_mut!(frame_context);
    let active_context = if input.flags & 2 == 0 {
        std::ptr::addr_of_mut!(exception_context)
    } else {
        dispatcher_context
    };
    let mut dispatcher = DispatcherContext {
        control_pc: input.control_pc,
        image_base: input.image_base,
        function_entry: input.function_entry,
        establisher_frame: input.frame,
        target_pc: input.target_pc,
        context: dispatcher_context,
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
    let result = unsafe { handler(&mut record, input.frame, active_context, &mut dispatcher) };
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
        172 => riko_capture_guest_context as *const () as usize,
        173 => virtual_unwind as *const () as usize,
        226 => scoped_unhandled_exception_filter as *const () as usize,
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
