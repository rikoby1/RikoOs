//! Compiled x64 fixture. All guest entry points belong to this module.
#![cfg(target_arch = "x86_64")]

type HostDispatch = extern "C" fn(u32, u64, u64, u64, u64, u64, u64) -> u32;
type GuestImport = extern "win64" fn(&FixtureModule, u32, u64, u64, u64, u64, u64, u64) -> u32;
type TlsCallback = extern "win64" fn(&FixtureModule, u32, usize);
type GuestEntry = extern "win64" fn(&FixtureModule) -> u32;

const PROCESS_ATTACH: u32 = 1;
const TLS_FIRST: u32 = 1;
const TLS_SECOND: u32 = 2;
const CHECK_ARGS: u32 = 3;
const ENQUEUE_REQUEST: u32 = 0x18;
const ENQUEUE_STATUS: u32 = 0x20;
const SUBMIT: u32 = 0x30;

#[repr(C)]
struct FixtureModule {
    dispatch: HostDispatch,
    import: GuestImport,
}

extern "win64" fn forward(
    module: &FixtureModule, op: u32, a: u64, b: u64, c: u64, d: u64, e: u64, f: u64,
) -> u32 {
    (module.dispatch)(op, a, b, c, d, e, f)
}

extern "win64" fn tls_first(module: &FixtureModule, reason: u32, reserved: usize) {
    (module.import)(module, TLS_FIRST, reason.into(), reserved as u64, 0, 0, 0, 0);
}

extern "win64" fn tls_second(module: &FixtureModule, reason: u32, reserved: usize) {
    (module.import)(module, TLS_SECOND, reason.into(), reserved as u64, 0, 0, 0, 0);
}

extern "win64" fn entry(module: &FixtureModule) -> u32 {
    let status = (module.import)(
        module, CHECK_ARGS, 0x1234_5678_9abc_def0, 2, 3, 4, 5, 0xfedc_ba98_7654_3210,
    );
    if status != 0 {
        return status;
    }
    for slot in [ENQUEUE_REQUEST, ENQUEUE_STATUS, SUBMIT] {
        let status = (module.import)(module, slot, 0, 0, 0, 0, 0, 0);
        if status != 0 {
            return status;
        }
    }
    0
}

#[no_mangle]
pub extern "C" fn riko_run_fixture(dispatch: HostDispatch) -> u32 {
    // Keep the fixture's import call indirect in optimized test builds.
    let import = std::hint::black_box(forward as GuestImport);
    let module = FixtureModule { dispatch, import };
    let callbacks: [TlsCallback; 2] = [tls_first, tls_second];
    for callback in callbacks {
        callback(&module, PROCESS_ATTACH, 0);
    }
    let guest_entry: GuestEntry = entry;
    guest_entry(&module)
}
