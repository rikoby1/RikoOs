"""Run a trusted, separately linked AMD64 PE application in the scoped native runtime."""
import argparse
from contextlib import ExitStack
import ctypes
from graphlib import CycleError, TopologicalSorter
import json
from pathlib import Path
import platform
import struct
import subprocess
import sys
import tempfile

from .dependencies import import_family
from .d3d12_session import D3D12_CREATE, D3D12_OPERATIONS, DXGI_EXPORTS, EVENT_EXPORTS, D3D12Session
from .application_services import APPLICATION_CALL, APPLICATION_OPERATION, ApplicationServices
from .file_calls import CREATE_FILE2, CREATE_FILE2_CALL, HANDLE_API, INVALID_HANDLE, FileCalls
from .guest import install_security_cookie, install_tls, patch_image, resolve_imports, security_cookie_rva
from .live_unwind import LiveUnwind
from .module_calls import BEGIN_DYNAMIC, BEGIN_WORKER, END_WORKER, DISABLE_THREAD_LIBRARY_CALLS, LoadedModule, ModuleCalls
from .native_abi import CrtImage, FILE_HOST, ModuleInitializer, TlsInput, build_native
from .native_exports import (DYNAMIC_MODULE_SYMBOLS, FILE_SYMBOLS, FIXTURE_ONLY_IMPORTS, GUEST_WORKER, KNOWN_NATIVE_IMPORTS,
                             MODULE_FILENAMES, NATIVE_ALIASES, PROCESS_SYMBOLS, SCARLETT_DEVICE, SCARLETT_SERIALIZER,
                             SCARLETT_VA, UNHANDLED_FILTER_SCOPED,
                             UNWIND_VIRTUAL, WINMAIN_COMMAND_LINE, win32_bindings)
from .native_image import check_code_targets, load_fixture, page_permissions
from .pe_image import map_image, map_library
from .vulkan_session import VULKAN_DLL, VULKAN_OPERATIONS, VulkanSession
from .storage_session import CODEC_IMPORT, OPERATIONS as STORAGE_OPERATIONS, STORAGE_FACTORY_IMPORT, StorageSession

MAX_IMAGE_BYTES = 128 * 1024 * 1024
MAX_LIBRARIES = 32
HOST_OPERATIONS = {
    38: "GetModuleHandleA", 39: "GetModuleHandleW", 40: "GetProcAddress", 222: "GetModuleHandleExW",
    DISABLE_THREAD_LIBRARY_CALLS: "DisableThreadLibraryCalls", BEGIN_WORKER: "WorkerAttach", END_WORKER: "WorkerDetach",
}
FILE_OPERATIONS = dict(enumerate(FILE_SYMBOLS, 7)) | {CREATE_FILE2_CALL: CREATE_FILE2}


def emit(event, **fields):
    print(json.dumps({"event": event, **fields}), flush=True)


def plan_imports(images, native):
    """Resolve named and ordinal imports over an explicit package without executing code."""
    graph, targets, errors = {}, {}, []
    for name, (image, _) in images.items():
        required = {}
        for delay, entries in ((False, image.imports), (True, image.delay_imports)):
            for item in entries:
                dll = item.dll.casefold()
                symbol = item.symbol if item.symbol is not None else item.ordinal
                key = dll, symbol
                family = import_family(dll, symbol)
                if dll in (VULKAN_DLL, D3D12_CREATE[0], "dxgi.dll"):
                    family = "graphics"
                reason = "delay_import" if delay else None
                if reason is None and key in native:
                    continue
                if reason is None and dll in images and dll != "<exe>":
                    provider = images[dll][0]
                    export = (provider.exports or {}).get(symbol)
                    if export is None:
                        reason = "missing_export"
                    elif export.rva is None:
                        reason = "forwarded_export"
                    else:
                        try:
                            check_code_targets(provider, export.rva)
                        except ValueError:
                            reason = "export_is_not_executable"
                        else:
                            required[key] = export.rva
                            continue
                if reason is None:
                    if key == APPLICATION_CALL:
                        reason = "application_services_disabled"
                    elif dll == "dxgi.dll":
                        reason = "dxgi_swapchain_unavailable"
                    elif key in KNOWN_NATIVE_IMPORTS or key in FIXTURE_ONLY_IMPORTS or key == GUEST_WORKER:
                        reason = "provider_outside_application_profile"
                    elif family == "graphics":
                        reason = "graphics_abi_unavailable"
                    else:
                        reason = "missing_provider"
                errors.append(dict(module=name, dll=dll, symbol=symbol, iat_rva=item.iat_rva,
                                   family=family, reason=reason))
        targets[name] = required
        graph[name] = tuple(dict.fromkeys(dll for dll, _ in required))
    if errors:
        return (), targets, errors
    try:
        order = tuple(TopologicalSorter(graph).static_order())
    except CycleError:
        raise ValueError("Cyclic application DLL imports") from None
    required = {"<exe>"}
    for name in reversed(order):
        if name in required:
            required.update(graph[name])
    if required != images.keys():
        raise ValueError("Explicit DLLs must be reachable from the executable's static imports")
    return order, targets, []


def image_layout(name, image):
    if image.load_config and (image.load_config.guard_flags or image.load_config.guard_targets_present):
        raise ValueError(f"{name}: unsupported PE load configuration")
    cookie = security_cookie_rva(image)
    if image.tls and sys.platform != "linux":
        raise ValueError(f"{name}: static PE TLS requires Linux AMD64")
    if not image.relocations:
        raise ValueError(f"{name}: image cannot be relocated by this loader")
    if name == "<exe>" or image.entry:
        check_code_targets(image, image.entry)
    if image.tls:
        check_code_targets(image, *image.tls.callbacks)
    tuple(page_permissions(image))
    code = [s for s in image.sections if s.flags & 0x20000000]
    if len(code) != 1:
        raise ValueError(f"{name}: expected one executable section")
    writable = next((s for s in image.sections if s.name == ".data" and s.flags & 0x80000000), None)
    tables = next((s for s in image.sections if s.name == ".rdata" and s.flags & 0x40000000
                   and not s.flags & 0x80000000), None)
    cr = CrtImage(code[0].rva, min(code[0].raw_size, code[0].virtual_size),
                  tables.rva if tables else 0, min(tables.raw_size, tables.virtual_size) if tables else 0,
                  image.size, image.unwind_rva, image.unwind_entries)
    return cr, writable, cookie


def run_package(executable, libraries, gateway, *, preflight_only=False, assets=None, gpu=None, vulkan=False,
                d3d12=False, directstorage=False, dxgi=False, dxil_spirv=None):
    if dxgi and not d3d12:
        raise ValueError("DXGI requires the D3D12 application profile")
    if dxil_spirv is not None:
        dxil_spirv = dxil_spirv.resolve(strict=True)
        if not d3d12 or not dxil_spirv.is_file():
            raise ValueError("dxil-spirv requires D3D12 and a trusted host executable")
    if directstorage and assets is None:
        raise ValueError("DirectStorage requires an explicit read-only asset mount")
    if len(libraries) > MAX_LIBRARIES:
        raise ValueError("Application DLL limit exceeded")
    paths = {path.name.casefold(): path for path in libraries}
    if len(paths) != len(libraries) or any(path.suffix.casefold() != ".dll" for path in libraries):
        raise ValueError("Explicit DLL basenames must be unique")
    images = {"<exe>": map_image(executable, MAX_IMAGE_BYTES)}
    remaining = MAX_IMAGE_BYTES - images["<exe>"][0].size
    for name, path in paths.items():
        images[name] = map_library(path, remaining)
        remaining -= images[name][0].size
    gateway.riko_win32_export.argtypes = [ctypes.c_uint32]
    gateway.riko_win32_export.restype = ctypes.c_size_t
    native = win32_bindings(gateway.riko_win32_export, files=assets is not None, thread=True, crt=True,
                            unwind=True, modules=True, sync=True,
                            guest_worker=True, thread_lifecycle=True, unwind_snapshot=True, crt_cleanup=True,
                            unhandled_filter=True)
    native["kernel32.dll", UNWIND_VIRTUAL[1]] = native[UNWIND_VIRTUAL]
    native["kernel32.dll", UNHANDLED_FILTER_SCOPED[1]] = native[UNHANDLED_FILTER_SCOPED]
    unavailable = set((*DYNAMIC_MODULE_SYMBOLS, *MODULE_FILENAMES, *PROCESS_SYMBOLS, WINMAIN_COMMAND_LINE))
    native = {key: address for key, address in native.items() if NATIVE_ALIASES.get(key, key) not in unavailable}
    if assets is not None or gpu is not None:
        native[APPLICATION_CALL] = gateway.riko_win32_export(APPLICATION_OPERATION)
    if vulkan:
        native.update({(VULKAN_DLL, name): gateway.riko_win32_export(operation)
                       for operation, name in VULKAN_OPERATIONS.items()})
    if d3d12:
        native[D3D12_CREATE] = gateway.riko_win32_export(240)
        native[SCARLETT_SERIALIZER] = gateway.riko_win32_export(330)
        native[SCARLETT_DEVICE] = gateway.riko_win32_export(331)
        native[SCARLETT_VA] = gateway.riko_win32_export(332)
        native.update({("kernel32.dll", key): gateway.riko_win32_export(operation)
                       for key, operation in EVENT_EXPORTS.items()})
        native[(HANDLE_API, "CloseHandle")] = native["kernel32.dll", "CloseHandle"]
    if dxgi:
        native.update({key: gateway.riko_win32_export(operation) for key, operation in DXGI_EXPORTS.items()})
    if directstorage:
        native[STORAGE_FACTORY_IMPORT] = gateway.riko_win32_export(280)
        native[CODEC_IMPORT] = gateway.riko_win32_export(297)
    order, targets, errors = plan_imports(images, native)
    if errors:
        for blocker in errors:
            emit("unresolved_import", **blocker)
        return 2
    layouts = {name: image_layout(name, image) for name, (image, _) in images.items()}
    emit("preflight_complete", modules=list(order), static_tls=sum(image.tls is not None for image, _ in images.values()))
    if preflight_only:
        return 0

    bases, initializers, buffers, tls_inputs = {}, {}, [], []
    readable, writable_regions = [], []
    with ExitStack() as stack:
        for slot, name in enumerate(order):
            image, mapped = images[name]
            local = dict(native)
            local.update({key: bases[key[0]] + rva for key, rva in targets[name].items()})
            bindings = resolve_imports(image.imports, local)
            template = []
            _, writable, cookie = layouts[name]
            def prepare(base):
                patch_image(mapped, image, base, bindings)
                if cookie is not None:
                    install_security_cookie(mapped, cookie)
                if image.tls:
                    template.append(install_tls(mapped, image.tls, slot))

            base = bases[name] = stack.enter_context(load_fixture(image, mapped, prepare))
            callbacks = (ctypes.c_size_t * len(image.tls.callbacks))(*image.tls.callbacks) if image.tls else (
                ctypes.c_size_t * 0)()
            buffers.append(callbacks)
            if template:
                storage = ctypes.create_string_buffer(template[0])
                buffers.append(storage)
                tls_inputs.append(TlsInput(ctypes.addressof(storage), len(template[0]), slot, image.tls.alignment))
            initializers[name] = ModuleInitializer(
                base, image.entry, callbacks, len(callbacks), writable.rva if writable else 0,
                writable.virtual_size if writable else 0,
            )
            for section in image.sections:
                # Use the mapped section's exact extent, including zero-fill, for host-dispatched calls.
                # The native fixture initializer's single .data window is a separate contract.
                can_read = section.flags & 0x40000000
                can_write = section.flags & 0x80000000
                if not section.virtual_size or not (can_read or can_write):
                    continue
                address = base + section.rva
                region = (address, (ctypes.c_ubyte * section.virtual_size).from_address(address))
                if can_read:
                    readable.append(region)
                if can_write:
                    writable_regions.append(region)
            emit("mapped", module=name)

        dll_names = tuple(name for name in order if name != "<exe>")
        dlls = (ModuleInitializer * len(dll_names))(*(initializers[name] for name in dll_names))
        types = [ctypes.c_size_t, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t), ctypes.c_size_t,
                 FILE_HOST, ctypes.c_size_t, ctypes.c_size_t, ctypes.POINTER(ModuleInitializer), ctypes.c_size_t]
        crt = (CrtImage * len(order))(*(layouts[name][0] for name in ("<exe>", *dll_names)))
        main = initializers["<exe>"]
        errors = []
        module_errors = []
        d3d12_session = (D3D12Session(gateway, gpu or 0, readable, writable_regions, emit,
                                     dxgi=dxgi, dxil_spirv=dxil_spirv) if d3d12 else None)
        if d3d12_session is not None:
            stack.callback(d3d12_session.close)
        services = ApplicationServices(assets, gpu, readable, writable_regions, emit, d3d12=d3d12_session)
        stack.callback(services.close)
        vulkan_session = VulkanSession(native, readable, writable_regions, emit) if vulkan else None
        if vulkan_session is not None:
            stack.callback(vulkan_session.close)
        files = (FileCalls(services.assets, bytearray(), 0, module_errors.append,
                           read_only=readable, writable=writable_regions) if services.assets else None)
        storage_session = StorageSession(gateway, services, files) if directstorage else None
        if storage_session is not None:
            stack.callback(storage_session.close)
        gateway.riko_notify_module_fixture.argtypes = [ctypes.POINTER(ModuleInitializer), ctypes.c_uint32, ctypes.c_uint32]
        gateway.riko_notify_module_fixture.restype = ctypes.c_uint32
        initializers_by_base = {item.base: item for item in initializers.values()}
        main_tls_events = images["<exe>"][0].tls is not None
        if main_tls_events:
            # Only the EXE's TLS callbacks participate in worker notifications.
            initializers_by_base[main.base] = ModuleInitializer(
                main.base, 0, main.callbacks, main.count, main.writable_rva, main.writable_size,
            )
        module_calls = ModuleCalls(
            LoadedModule(executable.name, main.base, images["<exe>"][0]),
            tuple(LoadedModule(name, bases[name], images[name][0]) for name in dll_names),
            readable, module_errors.append, thread_events=True, main_tls_events=main_tls_events,
            notify=lambda module, reason, ending: gateway.riko_notify_module_fixture(
                ctypes.byref(initializers_by_base[module.base]), reason, ending,
            ), writable=writable_regions,
        )
        module_calls.invoke(BEGIN_DYNAMIC, ())
        live_unwind = LiveUnwind(gateway, images, bases)

        @FILE_HOST
        def dispatch(operation, parameters, count, error_out):
            if operation == 173:
                try:
                    return live_unwind.invoke(*parameters[:count])
                except (ValueError, KeyError, struct.error) as error:
                    emit("guest_api_error", api="RtlVirtualUnwind", detail=str(error), win32_error=50)
                    error_out[0] = 50
                    return 0
            if operation in EVENT_EXPORTS.values():
                args = parameters[:count]
                if operation == 328 and files is not None and not d3d12_session.is_event_handle(args[0]):
                    module_errors.clear()
                    result = files.close(args[0])
                    if module_errors:
                        error_out[0] = module_errors[-1]
                    return result
                return d3d12_session.event_call(operation, args, error_out)
            if operation in STORAGE_OPERATIONS:
                if storage_session is not None:
                    try:
                        return storage_session.invoke(operation, parameters[:count])
                    except Exception as error:
                        errors.append(f"DirectStorage operation {operation}: {error}")
                        return 0x80004005
                return 0x80004001
            if operation in D3D12_OPERATIONS:
                if d3d12_session is not None:
                    try:
                        return d3d12_session.invoke(operation, parameters[:count])
                    except Exception as error:
                        errors.append(f"{D3D12_OPERATIONS[operation]}: {error}")
                        return 0x80004005
                return 0x80004001
            if operation in VULKAN_OPERATIONS:
                if vulkan_session is not None:
                    try:
                        return vulkan_session.invoke(operation, parameters[:count]) & 0xffffffffffffffff
                    except Exception as error:
                        errors.append(f"{VULKAN_OPERATIONS[operation]}: {error}")
                return 0 if operation in (232, 237, 239) else 0xfffffffd
            if operation == APPLICATION_OPERATION:
                if count == 5 and (assets is not None or gpu is not None):
                    try:
                        return services.invoke(*parameters[:count])
                    except Exception as error:
                        errors.append(str(error))
                        return 0x80004005
                return 0x80004001
            file_api = FILE_OPERATIONS.get(operation)
            api = file_api[1] if file_api else HOST_OPERATIONS.get(operation)
            if api is None:
                errors.append(f"Unsupported native host operation {operation}")
                error_out[0] = 50
                return 0
            try:
                module_errors.clear()
                args = parameters[:count]
                if file_api:
                    if files is None:
                        error_out[0] = 50
                        return INVALID_HANDLE if operation in (7, CREATE_FILE2_CALL) else 0
                    if operation == 10:
                        args[1] = ctypes.c_int64(args[1]).value
                    result = files.exports[file_api](*args)
                else:
                    result = module_calls.invoke(operation, args)
                if module_errors:
                    error_out[0] = module_errors[-1]
                    context = {}
                    if operation == 40:
                        module = module_calls.by_handle.get(args[0])
                        context["module"] = module.name if module else None
                        try:
                            context["symbol"] = (args[1] if args[1] <= 0xffff
                                                 else module_calls._read_name(args[1], False))
                        except ValueError:
                            context["symbol"] = None
                    emit("guest_api_error", api=api, win32_error=module_errors[-1], **context)
                return result
            except Exception as error:
                errors.append(str(error))
                error_out[0] = 87
                return INVALID_HANDLE if operation in (7, CREATE_FILE2_CALL) else 0

        args = [main.base, main.entry, main.callbacks, main.count, dispatch,
                main.writable_rva, main.writable_size, dlls, len(dlls)]
        if tls_inputs:
            launch = gateway.riko_start_static_tls_chain_fixture
            vector = (TlsInput * len(tls_inputs))(*tls_inputs)
            types.extend((ctypes.POINTER(TlsInput), ctypes.c_size_t))
            args.extend((vector, len(vector)))
        else:
            launch = gateway.riko_start_crt_chain_fixture
        launch.argtypes = [*types, ctypes.POINTER(CrtImage)]
        launch.restype = ctypes.c_uint32
        result = launch(*args, crt)
        for detail in errors:
            emit("dispatch_error", detail=detail)
        emit("guest_result", value=result)
        if errors or any(session is not None and session.failed for session in (d3d12_session, storage_session)):
            return 1
        return result if result <= 255 else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    parser.add_argument("--dll", action="append", type=Path, default=[])
    parser.add_argument("--preflight", action="store_true")
    parser.add_argument("--trusted-test", action="store_true", help="Execute only a trusted test program")
    parser.add_argument("--assets", type=Path, help="Expose this directory as read-only guest D:\\")
    parser.add_argument("--gpu", type=int, choices=range(32), metavar="INDEX", help="Enable Vulkan presentation")
    parser.add_argument("--vulkan", action="store_true", help="Enable the Win64 Vulkan loader startup profile")
    parser.add_argument("--d3d12", action="store_true", help="Enable the scoped D3D12 device and resource profile")
    parser.add_argument("--dxgi", action="store_true", help="Enable windowed D3D12 swapchains with --d3d12")
    parser.add_argument("--dxil-spirv", type=Path, help="Trusted host dxil-spirv executable for the D3D12 root profile")
    parser.add_argument("--directstorage", action="store_true", help="Enable scoped DirectStorage COM with --assets")
    args = parser.parse_args(argv)
    if platform.machine().lower() not in ("amd64", "x86_64") or sys.platform not in ("linux", "win32"):
        parser.error("AMD64 Linux or Windows development host required")
    if not args.preflight and not args.trusted_test:
        parser.error("Execution requires --trusted-test")
    try:
        with tempfile.TemporaryDirectory() as directory:
            gateway = build_native(Path(directory))
            try:
                return run_package(args.image, args.dll, gateway, preflight_only=args.preflight,
                                   assets=args.assets, gpu=args.gpu, vulkan=args.vulkan, d3d12=args.d3d12,
                                   directstorage=args.directstorage, dxgi=args.dxgi, dxil_spirv=args.dxil_spirv)
            finally:
                if sys.platform == "win32":
                    from _ctypes import FreeLibrary
                    FreeLibrary(gateway._handle)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        emit("launch_error", detail=str(error))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
