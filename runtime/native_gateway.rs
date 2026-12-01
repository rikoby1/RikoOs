//! Compiled x64 fixture. All guest entry points belong to this module.
#![cfg(target_arch = "x86_64")]

mod native_crt;
mod native_d3d12;
mod native_convert;
mod native_ctype;
mod native_files;
mod native_host;
mod native_math;
mod native_modules;
mod native_process;
mod native_static_tls;
mod native_strings;
mod native_storage;
mod native_storage_app;
mod native_vulkan;
mod native_sync;
mod native_thread;
mod native_unwind;
mod native_vmem;
mod native_win32;
mod native_xmem;

type HostDispatch = extern "C" fn(u32, u64, u64, u64, u64, u64, u64) -> u32;
type GuestImport = extern "win64" fn(&FixtureModule, u32, u64, u64, u64, u64, u64, u64) -> u32;
type TlsCallback = extern "win64" fn(&FixtureModule, u32, usize);
type GuestEntry = extern "win64" fn(&FixtureModule) -> u32;

const PROCESS_ATTACH: u32 = 1;

/// The caller must supply the sealed, reviewed process-attach callback only.
#[no_mangle]
pub unsafe extern "C" fn riko_probe_title_process_attach(address: usize) -> u32 {
    if address == 0 { return 0x8007_0057; }
    let callback: unsafe extern "win64" fn(usize, u32, usize) = unsafe { std::mem::transmute(address) };
    // A compact probe has no guest image base. The reviewed branch never reads RCX.
    unsafe { callback(0, PROCESS_ATTACH, 0) };
    0
}

/// The caller must supply the sealed, reviewed slot-zero TLS leaf and template.
#[cfg(target_os = "linux")]
#[no_mangle]
pub unsafe extern "C" fn riko_probe_title_tls_leaf(
    address: usize,
    template: *const u8,
    size: usize,
    alignment: usize,
) -> u32 {
    const MARKER: usize = 0x468;
    const EXPECTED: u32 = 0xc12f_4488;
    if address == 0 || size < MARKER + 4 {
        return 0x8007_0057;
    }
    let leaf: unsafe extern "win64" fn() = unsafe { std::mem::transmute(address) };
    let inputs = [native_static_tls::TlsInput { template, size, slot: 0, alignment }];
    unsafe {
        native_static_tls::execute(&inputs, || {
            let vector: *const *mut u8;
            std::arch::asm!("mov {}, gs:[0x58]", out(reg) vector, options(readonly, nostack, preserves_flags));
            let marker = vector.read().add(MARKER).cast::<u32>();
            if marker.read_unaligned() != EXPECTED {
                return 0x8007_0057;
            }
            leaf();
            if marker.read_unaligned() == 0 { 0 } else { 0x8000_4005 }
        })
    }
}

const TLS_FIRST: u32 = 1;
const TLS_SECOND: u32 = 2;
const CHECK_ARGS: u32 = 3;

#[repr(C)]
struct FixtureModule {
    dispatch: HostDispatch,
    import: GuestImport,
    request: [u8; 0x48],
    cancel_decoy: bool,
}

extern "win64" fn forward(
    module: &FixtureModule,
    op: u32,
    a: u64,
    b: u64,
    c: u64,
    d: u64,
    e: u64,
    f: u64,
) -> u32 {
    (module.dispatch)(op, a, b, c, d, e, f)
}

extern "win64" fn tls_first(module: &FixtureModule, reason: u32, reserved: usize) {
    (module.import)(
        module,
        TLS_FIRST,
        reason.into(),
        reserved as u64,
        0,
        0,
        0,
        0,
    );
}

extern "win64" fn tls_second(module: &FixtureModule, reason: u32, reserved: usize) {
    (module.import)(
        module,
        TLS_SECOND,
        reason.into(),
        reserved as u64,
        0,
        0,
        0,
        0,
    );
}

extern "win64" fn entry(module: &FixtureModule) -> u32 {
    let status = (module.import)(
        module,
        CHECK_ARGS,
        0x1234_5678_9abc_def0,
        2,
        3,
        4,
        5,
        0xfedc_ba98_7654_3210,
    );
    if status != 0 {
        return status;
    }
    native_storage::round_trip(module.dispatch, &module.request, module.cancel_decoy)
}

#[no_mangle]
pub extern "C" fn riko_run_fixture(dispatch: HostDispatch, request: Option<&[u8; 0x48]>) -> u32 {
    run_fixture(dispatch, request, false)
}

#[no_mangle]
pub extern "C" fn riko_run_cancel_fixture(dispatch: HostDispatch, request: Option<&[u8; 0x48]>) -> u32 {
    run_fixture(dispatch, request, true)
}

fn run_fixture(dispatch: HostDispatch, request: Option<&[u8; 0x48]>, cancel_decoy: bool) -> u32 {
    let Some(request) = request else {
        return 0x8007_0057;
    };
    // Keep the fixture's import call indirect in optimized test builds.
    let import = std::hint::black_box(forward as GuestImport);
    let module = FixtureModule {
        dispatch,
        import,
        request: *request,
        cancel_decoy,
    };
    let callbacks: [TlsCallback; 2] = [tls_first, tls_second];
    for callback in callbacks {
        callback(&module, PROCESS_ATTACH, 0);
    }
    let guest_entry: GuestEntry = entry;
    guest_entry(&module)
}

// Both explicit ABIs are used even when the test runs on Windows.
type SysvCheck = extern "sysv64" fn(u64, u64, u64, u64, u64, u64, u64) -> u64;
type Win64Probe = extern "win64" fn(SysvCheck, u64, u64, u64, u64, u64, u64, u64) -> u64;

extern "sysv64" fn sysv_check(a: u64, b: u64, c: u64, d: u64, e: u64, f: u64, g: u64) -> u64 {
    a ^ (b << 4) ^ (c << 8) ^ (d << 12) ^ (e << 16) ^ (f << 20) ^ (g << 24)
}

extern "win64" fn win64_probe(
    check: SysvCheck,
    a: u64,
    b: u64,
    c: u64,
    d: u64,
    e: u64,
    f: u64,
    g: u64,
) -> u64 {
    check(a, b, c, d, e, f, g)
}

#[no_mangle]
pub extern "C" fn riko_probe_sysv() -> u64 {
    let probe = std::hint::black_box(win64_probe as Win64Probe);
    probe(
        std::hint::black_box(sysv_check as SysvCheck),
        1,
        2,
        3,
        4,
        5,
        6,
        7,
    )
}

extern "win64" fn fixture_hash(value: u32) -> u32 {
    value ^ 0x1357_2468
}

#[no_mangle]
pub extern "C" fn riko_fixture_import() -> usize {
    fixture_hash as extern "win64" fn(u32) -> u32 as usize
}

#[no_mangle]
pub extern "C" fn riko_win32_export(id: u32) -> usize {
    match id {
        1..=6 | 19..=21 | 29 | 55..=56 | 120..=124 | 152..=156 | 159..=160 => native_win32::address(id),
        7..=11 => native_files::address(id),
        24..=25 | 28 => native_vmem::address(id),
        26..=27 => native_xmem::address(id),
        30..=36 | 84..=86 | 157..=158 | 224 => native_crt::address(id),
        37 | 119 | 172..=173 | 226 => native_unwind::address(id),
        38..=40 => native_modules::address(id),
        41..=54 | 128..=151 | 183..=186 => native_math::address(id),
        57..=63 | 171 => native_process::address(id),
        64..=72 => native_ctype::address(id),
        161..=170 | 178..=182 | 187 => native_strings::address(id),
        188..=196 => native_convert::address(id),
        197 => native_files::address(id),
        198 => native_win32::address(id),
        199..=201 => native_strings::address(id),
        202 => native_convert::address(id),
        203..=212 => native_strings::address(id),
        213..=219 => native_modules::address(id),
        222 | 225 => native_modules::address(id),
        231 => native_host::application_call as *const () as usize,
        232..=239 => native_vulkan::address(id),
        240 => native_d3d12::create_device as *const () as usize,
        280 => native_storage_app::factory as *const () as usize,
        297 => native_storage_app::create_codec as *const () as usize,
        300 => native_d3d12::dxgi_factory as *const () as usize,
        309 => native_d3d12::create_window as *const () as usize,
        310 => native_d3d12::destroy_window as *const () as usize,
        325..=328 => native_d3d12::event_export(id),
        330..=332 => native_d3d12::scarlett_export(id),
        73..=83 | 111..=118 => native_sync::address(id),
        _ => native_thread::address(id),
    }
}

#[no_mangle]
pub extern "C" fn riko_probe_win32() -> u32 {
    native_win32::probe()
}

#[repr(C)]
pub struct ModuleInitializer {
    base: usize,
    entry: usize,
    callbacks: *const usize,
    count: usize,
    writable_rva: usize,
    writable_size: usize,
}

impl ModuleInitializer {
    fn writable(&self) -> Option<(usize, usize)> {
        if self.base == 0
            || self.base.checked_add(self.entry).is_none()
            || self.count > 64
            || self.callbacks.is_null()
        {
            return None;
        }
        let begin = self.base.checked_add(self.writable_rva)?;
        Some((begin, begin.checked_add(self.writable_size)?))
    }

    unsafe fn notify(&self, reason: u32, reserved: usize) -> bool {
        let (begin, end) = self.writable().unwrap();
        native_win32::with_writable(begin, end, || {
            let callbacks =
                || unsafe { notify_tls(self.base, self.callbacks, self.count, reason, reserved) };
            if reason == PROCESS_ATTACH || reason == 2 {
                callbacks();
            }
            let result = if self.entry == 0 {
                true
            } else {
                let dll_main: extern "win64" fn(usize, u32, usize) -> i32 =
                    unsafe { std::mem::transmute(self.base + self.entry) };
                dll_main(self.base, reason, reserved) != 0
            };
            if reason == 0 || reason == 3 {
                callbacks();
            }
            result
        })
    }
}

unsafe fn notify_tls(
    base: usize,
    callbacks: *const usize,
    count: usize,
    reason: u32,
    reserved: usize,
) {
    for &rva in unsafe { std::slice::from_raw_parts(callbacks, count) } {
        let callback: extern "win64" fn(usize, u32, usize) =
            unsafe { std::mem::transmute(base + rva) };
        callback(base, reason, reserved);
    }
}

/// # Safety
/// Valid only for the test's sealed synthetic mapping. Each offset must point
/// to an executable function with the stated Win64 signature in that mapping.
/// The writable range must belong to the same live mapping and stay writable
/// until this invocation returns.
#[no_mangle]
pub unsafe extern "C" fn riko_start_mapped_fixture(
    base: usize,
    entry: usize,
    callbacks: *const usize,
    count: usize,
    files: Option<native_host::HostCall>,
    writable_rva: usize,
    writable_size: usize,
) -> u32 {
    unsafe {
        let empty = [];
        riko_start_chain_fixture(
            base,
            entry,
            callbacks,
            count,
            files,
            writable_rva,
            writable_size,
            empty.as_ptr(),
            0,
        )
    }
}

/// # Safety
/// All images must be sealed synthetic fixtures whose code targets were
/// verified by the caller. Libraries arrive in dependency-first order.
#[no_mangle]
pub unsafe extern "C" fn riko_start_chain_fixture(
    base: usize,
    entry: usize,
    callbacks: *const usize,
    count: usize,
    files: Option<native_host::HostCall>,
    writable_rva: usize,
    writable_size: usize,
    libraries: *const ModuleInitializer,
    library_count: usize,
) -> u32 {
    unsafe { start_chain(base, entry, callbacks, count, files, writable_rva, writable_size, libraries, library_count, false) }
}

/// # Safety
/// The same fixture rules as riko_start_chain_fixture apply. The dispatcher
/// must own the allowlist of sealed dynamic mappings for this invocation.
#[no_mangle]
pub unsafe extern "C" fn riko_start_dynamic_chain_fixture(
    base: usize,
    entry: usize,
    callbacks: *const usize,
    count: usize,
    files: Option<native_host::HostCall>,
    writable_rva: usize,
    writable_size: usize,
    libraries: *const ModuleInitializer,
    library_count: usize,
) -> u32 {
    unsafe { start_chain(base, entry, callbacks, count, files, writable_rva, writable_size, libraries, library_count, true) }
}

/// # Safety
/// Only for a live, sealed dynamic mapping whose code targets were verified.
/// Call synchronously from the owning fixture's host dispatcher.
#[no_mangle]
pub unsafe extern "C" fn riko_notify_module_fixture(module: *const ModuleInitializer, reason: u32, terminating: u32) -> u32 {
    let Some(module) = (unsafe { module.as_ref() }) else { return 0 };
    if module.writable().is_none() || reason > 3 || terminating > 1 || (reason != 0 && terminating != 0) {
        return 0;
    }
    let marker = 0u8;
    let reserved = if terminating != 0 { std::ptr::from_ref(&marker) as usize } else { 0 };
    u32::from(unsafe { module.notify(reason, reserved) } || reason != PROCESS_ATTACH)
}

unsafe fn start_chain(
    base: usize,
    entry: usize,
    callbacks: *const usize,
    count: usize,
    files: Option<native_host::HostCall>,
    writable_rva: usize,
    writable_size: usize,
    libraries: *const ModuleInitializer,
    library_count: usize,
    dynamic: bool,
) -> u32 {
    if libraries.is_null() || library_count > 64 {
        return 0x8007_0057;
    }
    let main = ModuleInitializer {
        base,
        entry,
        callbacks,
        count,
        writable_rva,
        writable_size,
    };
    let Some((begin, end)) = main.writable() else {
        return 0x8007_0057;
    };
    let modules = unsafe { std::slice::from_raw_parts(libraries, library_count) };
    if modules.iter().enumerate().any(|(index, module)| {
        module.writable().is_none()
            || module.base == base
            || modules[..index]
                .iter()
                .any(|other| other.base == module.base)
    }) {
        return 0x8007_0057;
    }
    native_sync::scope(|| {
        native_crt::with_errno(|| {
            native_vmem::scope(|| {
                native_thread::scope(|| {
                    native_win32::with_writable(begin, end, || {
                        native_host::with_dispatch(files, || {
                            let static_load_marker = 0u8;
                            let reserved = std::ptr::from_ref(&static_load_marker) as usize;
                            for (index, module) in modules.iter().enumerate() {
                                if !unsafe { module.notify(PROCESS_ATTACH, reserved) } {
                                    for loaded in modules[..=index].iter().rev() {
                                        unsafe { loaded.notify(0, 0) };
                                    }
                                    native_thread::drain_fls();
                                    return 0x8007_045a; // ERROR_DLL_INIT_FAILED
                                }
                            }
                            unsafe { notify_tls(base, callbacks, count, PROCESS_ATTACH, 0) };
                            let result = if !dynamic || native_host::invoke(220, &[], 0) == 1 {
                                let start: extern "win64" fn() -> u32 =
                                    unsafe { std::mem::transmute(base + entry) };
                                let result = start();
                                native_crt::run_normal_exit();
                                if dynamic && native_host::invoke(221, &[], 0) != 1 {
                                    0x8007_045a
                                } else {
                                    result
                                }
                            } else {
                                0x8007_045a
                            };
                            for module in modules.iter().rev() {
                                unsafe { module.notify(0, reserved) };
                            }
                            native_thread::drain_fls();
                            result
                        })
                    })
                })
            })
        })
    })
}

/// Runs a sealed fixture on a dedicated host thread with an OS-managed stack.
///
/// # Safety
/// The same mapping and callback rules as riko_start_mapped_fixture apply. The
/// optional dispatcher must support calls from the worker thread.
#[no_mangle]
pub unsafe extern "C" fn riko_start_threaded_fixture(
    base: usize,
    entry: usize,
    callbacks: *const usize,
    count: usize,
    files: Option<native_host::HostCall>,
    writable_rva: usize,
    writable_size: usize,
    stack_size: usize,
) -> u32 {
    if callbacks.is_null() || count > 64 || !(256 * 1024..=16 * 1024 * 1024).contains(&stack_size) {
        return 0x8007_0057;
    }
    let callbacks = unsafe { std::slice::from_raw_parts(callbacks, count) }.to_vec();
    std::thread::Builder::new()
        .stack_size(stack_size)
        .spawn(move || unsafe {
            riko_start_mapped_fixture(
                base,
                entry,
                callbacks.as_ptr(),
                callbacks.len(),
                files,
                writable_rva,
                writable_size,
            )
        })
        .and_then(|thread| {
            thread
                .join()
                .map_err(|_| std::io::Error::other("Guest worker panicked"))
        })
        .unwrap_or(0x8000_4005)
}

#[no_mangle]
pub extern "C" fn riko_probe_guest_thread() -> u32 {
    u32::from(native_thread::scope(native_thread::probe))
}

#[no_mangle]
pub extern "C" fn riko_fixture_factory_export() -> usize {
    native_storage::fixture_factory_export()
}

extern "win64" fn fixture_graphics(op: u32, a: u32, b: u32, c: u32) -> u32 {
    native_host::invoke(223, &[op.into(), a.into(), b.into(), c.into()], 0x8000_4001) as u32
}

#[no_mangle]
pub extern "C" fn riko_fixture_graphics_export() -> usize {
    fixture_graphics as *const () as usize
}

/// # Safety
/// Only for the sealed storage PE fixture. path_rva must point to exactly the
/// fixture's 15 UTF-16 code units, and iid_rva to a 112-byte readable IID span.
#[no_mangle]
pub unsafe extern "C" fn riko_start_storage_fixture(
    base: usize,
    entry: usize,
    dispatch: HostDispatch,
    host_calls: Option<native_host::HostCall>,
    path_rva: usize,
    iid_rva: usize,
    writable_rva: usize,
    writable_size: usize,
) -> u32 {
    unsafe { start_storage_chain(base, entry, dispatch, host_calls, path_rva, iid_rva, writable_rva, writable_size, None) }
}

/// # Safety
/// The same sealed storage inputs as riko_start_storage_fixture apply. The
/// dispatcher owns the allowlist of sealed dynamic mappings. callbacks must
/// hold count verified executable RVAs for the duration of the call.
#[no_mangle]
pub unsafe extern "C" fn riko_start_dynamic_storage_fixture(
    base: usize,
    entry: usize,
    dispatch: HostDispatch,
    host_calls: Option<native_host::HostCall>,
    path_rva: usize,
    iid_rva: usize,
    writable_rva: usize,
    writable_size: usize,
    callbacks: *const usize,
    count: usize,
    crt: *const CrtImage,
) -> u32 {
    let Some(ranges) = (unsafe { crt.as_ref() }).and_then(|image| image.ranges(base)) else {
        return 0x8007_0057;
    };
    native_crt::with_images(vec![ranges], || unsafe {
        start_storage_chain(base, entry, dispatch, host_calls, path_rva, iid_rva, writable_rva, writable_size,
                            Some((callbacks, count)))
    })
}

unsafe fn start_storage_chain(
    base: usize,
    entry: usize,
    dispatch: HostDispatch,
    host_calls: Option<native_host::HostCall>,
    path_rva: usize,
    iid_rva: usize,
    writable_rva: usize,
    writable_size: usize,
    dynamic_tls: Option<(*const usize, usize)>,
) -> u32 {
    let (Some(path), Some(iid)) = (base.checked_add(path_rva), base.checked_add(iid_rva)) else {
        return 0x8007_0057;
    };
    let Some(iid_end) = iid.checked_add(112) else {
        return 0x8007_0057;
    };
    native_storage::with_mapped_factory(dispatch, path, iid, iid_end, || unsafe {
        let no_callbacks = [];
        let no_libraries = [];
        let (callbacks, count) = dynamic_tls.unwrap_or((no_callbacks.as_ptr(), 0));
        start_chain(base, entry, callbacks, count, host_calls,
                    writable_rva, writable_size, no_libraries.as_ptr(), 0, dynamic_tls.is_some())
    })
}

#[no_mangle]
pub extern "C" fn riko_probe_static_tls_layout() -> u32 {
    u32::from(native_static_tls::probe())
}

/// # Safety
/// Only for sealed fixture mappings and a readable relocated TLS template.
/// The TLS index in the image must already contain slot.
#[cfg(target_os = "linux")]
#[no_mangle]
pub unsafe extern "C" fn riko_start_static_tls_fixture(
    base: usize,
    entry: usize,
    callbacks: *const usize,
    count: usize,
    template: *const u8,
    size: usize,
    slot: usize,
    alignment: usize,
    writable_rva: usize,
    writable_size: usize,
) -> u32 {
    unsafe {
        native_static_tls::execute(&[native_static_tls::TlsInput { template, size, slot, alignment }], || {
            riko_start_mapped_fixture(
                base,
                entry,
                callbacks,
                count,
                None,
                writable_rva,
                writable_size,
            )
        })
    }
}

/// # Safety
/// The chain and templates must be live, sealed fixtures. Each module's
/// relocated TLS index must already match the corresponding input slot.
#[cfg(target_os = "linux")]
#[no_mangle]
pub unsafe extern "C" fn riko_start_static_tls_chain_fixture(
    base: usize,
    entry: usize,
    callbacks: *const usize,
    count: usize,
    files: Option<native_host::HostCall>,
    writable_rva: usize,
    writable_size: usize,
    libraries: *const ModuleInitializer,
    library_count: usize,
    tls: *const native_static_tls::TlsInput,
    tls_count: usize,
    crt_images: *const CrtImage,
) -> u32 {
    if tls.is_null() || tls_count > 65 {
        return 0x8007_0057;
    }
    unsafe {
        native_static_tls::execute(std::slice::from_raw_parts(tls, tls_count), || {
            riko_start_crt_chain_fixture(
                base, entry, callbacks, count, files, writable_rva, writable_size,
                libraries, library_count, crt_images,
            )
        })
    }
}

#[repr(C)]
pub struct CrtImage {
    code_rva: usize,
    code_size: usize,
    table_rva: usize,
    table_size: usize,
    image_size: usize,
    unwind_rva: usize,
    unwind_count: usize,
}

impl CrtImage {
    fn ranges(&self, base: usize) -> Option<native_crt::ImageRanges> {
        let range = |rva: usize, size: usize| {
            let begin = base.checked_add(rva)?;
            Some((begin, begin.checked_add(size)?))
        };
        if base == 0 || self.code_size == 0 {
            return None;
        }
        Some(native_crt::ImageRanges {
            code: range(self.code_rva, self.code_size)?,
            table: range(self.table_rva, self.table_size)?,
        })
    }
}

/// # Safety
/// Only for sealed synthetic mappings. Ranges must point to live executable
/// code and readable initializer tables. The array describes the EXE first,
/// followed by DLLs in the same order as libraries. When image_size is
/// supplied, the function table must be readable and belong to that image.
#[no_mangle]
pub unsafe extern "C" fn riko_start_crt_chain_fixture(
    base: usize,
    entry: usize,
    callbacks: *const usize,
    count: usize,
    files: Option<native_host::HostCall>,
    writable_rva: usize,
    writable_size: usize,
    libraries: *const ModuleInitializer,
    library_count: usize,
    images: *const CrtImage,
) -> u32 {
    if libraries.is_null() || images.is_null() || library_count > 64 {
        return 0x8007_0057;
    }
    let libraries_input = unsafe { std::slice::from_raw_parts(libraries, library_count) };
    let images = unsafe { std::slice::from_raw_parts(images, library_count + 1) };
    let bases = std::iter::once(base).chain(libraries_input.iter().map(|module| module.base));
    let mut ranges = Vec::with_capacity(images.len());
    let mut unwind = Vec::with_capacity(images.len());
    for (image, base) in images.iter().zip(bases) {
        let Some(range) = image.ranges(base) else {
            return 0x8007_0057;
        };
        ranges.push(range);
        if image.image_size != 0 {
            let Some(table) = base.checked_add(image.unwind_rva) else {
                return 0x8007_0057;
            };
            unwind.push((base, image.image_size, table, image.unwind_count));
        } else if image.unwind_rva != 0 || image.unwind_count != 0 {
            return 0x8007_0057;
        }
    }
    let start = || native_crt::with_images(ranges, || unsafe {
        riko_start_chain_fixture(
            base,
            entry,
            callbacks,
            count,
            files,
            writable_rva,
            writable_size,
            libraries,
            library_count,
        )
    });
    if unwind.is_empty() {
        start()
    } else {
        let ceiling: usize;
        unsafe { std::arch::asm!("mov {}, rsp", out(reg) ceiling, options(nomem, nostack, preserves_flags)) };
        unsafe { native_unwind::with_tables(&unwind, || native_unwind::with_stack_boundary(ceiling, start)) }
    }
}

/// # Safety
/// The range pairs describe live executable code and readable initializer
/// table bytes in a sealed synthetic PE. The caller validates those mappings.
#[no_mangle]
pub unsafe extern "C" fn riko_start_crt_fixture(
    base: usize,
    entry: usize,
    code_rva: usize,
    code_size: usize,
    table_rva: usize,
    table_size: usize,
    writable_rva: usize,
    writable_size: usize,
) -> u32 {
    let image = CrtImage {
        code_rva, code_size, table_rva, table_size, image_size: 0, unwind_rva: 0, unwind_count: 0,
    };
    let no_callbacks = [];
    let no_libraries = [];
    unsafe {
        riko_start_crt_chain_fixture(
            base,
            entry,
            no_callbacks.as_ptr(),
            0,
            None,
            writable_rva,
            writable_size,
            no_libraries.as_ptr(),
            0,
            &image,
        )
    }
}

/// # Safety
/// The same mapping requirements as riko_start_crt_fixture apply. The optional
/// host hook owns stream lifetimes and must remain callable until return.
#[no_mangle]
pub unsafe extern "C" fn riko_start_crt_stream_fixture(
    base: usize,
    entry: usize,
    code_rva: usize,
    code_size: usize,
    table_rva: usize,
    table_size: usize,
    writable_rva: usize,
    writable_size: usize,
    cleanup: Option<native_crt::StreamCleanup>,
) -> u32 {
    let Some(cleanup) = cleanup else {
        return 0x8007_0057;
    };
    native_crt::with_stream_cleanup(cleanup, || unsafe {
        riko_start_crt_fixture(base, entry, code_rva, code_size, table_rva, table_size, writable_rva, writable_size)
    })
}

/// # Safety
/// See call_handler_fixture. Input must point to a live descriptor.
#[no_mangle]
pub unsafe extern "C" fn riko_call_language_handler_fixture(input: *const native_unwind::HandlerInput) -> u32 {
    let Some(input) = (unsafe { input.as_ref() }) else {
        return 0x8007_0057;
    };
    unsafe { native_unwind::call_handler_fixture(input) }
}

/// # Safety
/// For sealed synthetic PE mappings only. The table must remain readable and
/// immutable for the duration of the call.
#[no_mangle]
pub unsafe extern "C" fn riko_start_unwind_fixture(
    files: Option<native_host::HostCall>,
    base: usize,
    entry: usize,
    image_size: usize,
    table_rva: usize,
    count: usize,
    writable_rva: usize,
    writable_size: usize,
) -> u32 {
    let Some(table) = base.checked_add(table_rva) else {
        return 0x8007_0057;
    };
    let ceiling: usize;
    unsafe { std::arch::asm!("mov {}, rsp", out(reg) ceiling, options(nomem, nostack, preserves_flags)) };
    native_unwind::with_stack_boundary(ceiling, || unsafe {
        native_unwind::with_tables(&[(base, image_size, table, count)], || {
            let no_callbacks = [];
            riko_start_mapped_fixture(
                base,
                entry,
                no_callbacks.as_ptr(),
                0,
                files,
                writable_rva,
                writable_size,
            )
        })
    })
}

/// # Safety
/// See native_unwind::copy_stack. Only the controlled unwind host may call this.
#[no_mangle]
pub unsafe extern "C" fn riko_copy_unwind_stack_fixture(rsp: usize, out: *mut u8, len: usize) -> u32 {
    unsafe { native_unwind::copy_stack(rsp, out, len) }
}

/// # Safety
/// The destination must be a disjoint host-owned buffer of capacity bytes.
#[no_mangle]
pub unsafe extern "C" fn riko_snapshot_live_unwind_stack(rsp: usize, out: *mut u8, capacity: usize) -> usize {
    unsafe { native_unwind::snapshot_live_stack(rsp, out, capacity) }
}

/// # Safety
/// Valid for sealed fixtures. The input record and its buffers must be readable.
#[no_mangle]
pub unsafe extern "C" fn riko_start_process_fixture(
    base: usize,
    entry: usize,
    callbacks: *const usize,
    count: usize,
    files: Option<native_host::HostCall>,
    writable_rva: usize,
    writable_size: usize,
    libraries: *const ModuleInitializer,
    library_count: usize,
    input: *const native_process::ProcessInput,
) -> u32 {
    let Some(input) = (unsafe { input.as_ref() }) else {
        return 0x8007_0057;
    };
    unsafe {
        native_process::with_parameters(input, || {
            riko_start_chain_fixture(
                base,
                entry,
                callbacks,
                count,
                files,
                writable_rva,
                writable_size,
                libraries,
                library_count,
            )
        })
    }
}

#[no_mangle]
pub extern "C" fn riko_probe_critical_section() -> u32 {
    u32::from(native_sync::probe())
}

#[no_mangle]
pub extern "C" fn riko_probe_condition_variable() -> u32 {
    u32::from(native_sync::probe_condition())
}
