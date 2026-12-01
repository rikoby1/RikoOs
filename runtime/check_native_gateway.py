"""Compile and test the synthetic x64 gateway and DirectStorage round trip."""
import ctypes
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import replace
import os
import math
from pathlib import Path
import platform
import struct
import sys
import tempfile
import threading
import time
import unittest
import zlib

from runtime.scarlett_storage import E_INVALIDARG, E_INVALIDDATA, E_PENDING, PAGE_DESTINATION, S_OK, StorageQueue
from runtime.pages import PAGE_SIZE, PageMemory
from runtime.xmem import PhysicalCalls
from runtime.asset_files import AssetFiles
from runtime.file_calls import DUPLICATE_ASSET_CALL, ERROR_INVALID_HANDLE, ERROR_NOT_SUPPORTED, INVALID_HANDLE, FileCalls
from runtime.file_calls import CREATE_FILE2, CREATE_FILE2_CALL
from runtime.fixture_pe import make_checked_string_fixture, make_folded_compare_fixture, make_slist_fixture, make_text_conversion_fixture, make_wcsdup_fixture
from runtime.native_exports import CRT_CHECKED_STRINGS, CRT_FOLDED_COMPARE, CRT_TEXT_CONVERT, CRT_WIDE_AND_BOUNDED, SLIST_INIT
from runtime.fixture_pe import (STORAGE_FACTORY_IMPORT, make_calendar_fixture, make_capture_fixture, make_condition_fixture, make_critical_section_fixture, make_crt_exit_fixture, make_crt_fixture, make_ctype_fixture, make_decompose_math_fixture, make_integer_conversion_fixture, make_narrow_string_fixture, make_string_fixture, make_exception_startup_fixture, make_export_library, make_file_fixture, make_fixture, make_fls_fixture, make_initialized_library, make_language_handler_fixture,
                                make_math_fixture, make_module_lookup_fixture, make_module_unwind_fixture, make_pointer_fixture, make_process_exit_fixture, make_process_fixture, make_process_library, make_processor_fixture, make_srw_fixture, make_static_tls_fixture, make_storage_fixture, make_thread_fixture,
                                make_unwind_fixture, make_virtual_unwind_fixture, make_virtual_memory_fixture)
from runtime.guest import install_tls, patch_image, resolve_imports
from runtime.native_exports import (CALENDAR_SYMBOLS, CONDITION_SYMBOLS, CRT_CTYPE_SYMBOLS, CRT_DECOMPOSE_SYMBOLS, CRT_INTEGER_SYMBOLS, CRT_NARROW_STRING_SYMBOLS, CRT_STRNCAT, CRT_STRING_SYMBOLS, CRT_EXIT_SYMBOLS, CRT_LOG_REMAINDER_SYMBOLS, CRT_MATH_SYMBOLS, CRT_PROCESS_EXIT, CRT_SYMBOLS, CRT_TRIG_SYMBOLS, CURRENT_PROCESS_SYMBOL, EXCEPTION_STARTUP_SYMBOLS, FILE_SYMBOLS, FLS_SYMBOLS, MODULE_SYMBOLS, POINTER_SYMBOLS, PROCESSOR_SYMBOLS, PROCESS_SYMBOLS, WINMAIN_COMMAND_LINE, SRW_SYMBOLS, SYNC_SYMBOLS, PHYSICAL_SYMBOLS,
                                    THREAD_SYMBOLS, TIME_SYMBOLS, UNWIND_CAPTURE, UNWIND_LOOKUP, UNWIND_PC, UNWIND_VIRTUAL, VMEM_QUERY_SYMBOL, VMEM_SYMBOLS,
                                    WIN32_CLOCK_SYMBOLS, WIN32_SYMBOLS, XMEM_SYMBOLS, win32_bindings)
from runtime.native_image import EXECUTE, READ, WRITE, check_code_targets, load_fixture, load_fixture_libraries, page_permissions
from runtime.module_calls import LoadedModule, ModuleCalls
from runtime.fixture_pe import make_dynamic_library_fixture
from runtime.fixture_pe import GRAPHICS_FIXTURE_CALL, GRAPHICS_FIXTURE_IMPORT, STARTUP_CRT_FAILURE
from runtime.native_exports import DYNAMIC_MODULE_SYMBOLS, MODULE_HANDLE_EX_W
from runtime.native_exports import CRT_SCOPED_CEXIT
from runtime.native_exports import DISABLE_THREAD_LIBRARY_CALLS_SCOPED, UNHANDLED_FILTER_SCOPED
from runtime.native_exports import GUEST_WORKER
from runtime.fixture_pe import make_disable_thread_calls_fixture, make_thread_notification_library, make_unhandled_filter_fixture
from runtime.fixture_pe import make_joined_worker_fixture
from runtime.module_calls import BEGIN_DYNAMIC, BEGIN_WORKER, END_DYNAMIC, END_WORKER
from runtime.crt_streams import CrtStreams
from runtime.fixture_pe import make_module_filename_fixture
from runtime.native_exports import MODULE_FILENAMES
from runtime.pe_image import map_image, map_library

from runtime.native_abi import SOURCE, FILE_HOST, CrtImage, ModuleInitializer, TlsInput, build_native
BUILD = Path(os.environ.get("RIKO_NATIVE_BUILD_DIR", SOURCE.parent.parent / "build")).resolve()
HOST = ctypes.CFUNCTYPE(ctypes.c_uint32, ctypes.c_uint32, *([ctypes.c_uint64] * 6))


class HandlerInput(ctypes.Structure):
    _fields_ = [(name, ctypes.c_size_t) for name in (
        "image_base", "image_size", "code_begin", "code_end", "handler",
        "handler_data", "function_entry", "control_pc", "frame",
    )] + [("code", ctypes.c_uint32), ("flags", ctypes.c_uint32),
         ("argument_count", ctypes.c_uint32), ("arguments", ctypes.c_size_t * 15),
         ("exception_context", ctypes.c_void_p), ("frame_context", ctypes.c_void_p),
         ("target_pc", ctypes.c_size_t)]


class ProcessInput(ctypes.Structure):
    _fields_ = [(name, kind) for name, kind in (
        ("argv", ctypes.c_void_p), ("argv_bytes", ctypes.c_size_t),
        ("environment", ctypes.c_void_p), ("environment_bytes", ctypes.c_size_t),
        ("command_line", ctypes.c_void_p), ("command_line_bytes", ctypes.c_size_t),
    )]


ABI_ARGS = (0x123456789abcdef0, 2, 3, 4, 5, 0xfedcba9876543210)
STREAM_CLEANUP = ctypes.CFUNCTYPE(ctypes.c_int32)


class NativeGateway(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if platform.machine().lower() not in {"amd64", "x86_64"} or sys.platform not in {"linux", "win32"}:
            raise RuntimeError("The gateway fixture requires x86-64 Windows or Linux and rustc")
        cls.library = build_native(BUILD)
        cls.library.riko_run_fixture.argtypes = [HOST, ctypes.POINTER(ctypes.c_uint8)]
        cls.library.riko_run_fixture.restype = ctypes.c_uint32
        cls.library.riko_run_cancel_fixture.argtypes = cls.library.riko_run_fixture.argtypes
        cls.library.riko_run_cancel_fixture.restype = ctypes.c_uint32
        cls.library.riko_probe_sysv.argtypes = []
        cls.library.riko_probe_sysv.restype = ctypes.c_uint64
        cls.library.riko_fixture_import.argtypes = []
        cls.library.riko_fixture_import.restype = ctypes.c_size_t
        cls.library.riko_win32_export.argtypes = [ctypes.c_uint32]
        cls.library.riko_win32_export.restype = ctypes.c_size_t
        cls.library.riko_probe_win32.argtypes = []
        cls.library.riko_probe_win32.restype = ctypes.c_uint32
        cls.library.riko_start_mapped_fixture.argtypes = [
            ctypes.c_size_t, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t), ctypes.c_size_t,
            FILE_HOST, ctypes.c_size_t, ctypes.c_size_t,
        ]
        cls.library.riko_start_mapped_fixture.restype = ctypes.c_uint32
        cls.library.riko_call_language_handler_fixture.argtypes = [ctypes.POINTER(HandlerInput)]
        cls.library.riko_call_language_handler_fixture.restype = ctypes.c_uint32
        cls.library.riko_start_chain_fixture.argtypes = [
            *cls.library.riko_start_mapped_fixture.argtypes, ctypes.POINTER(ModuleInitializer), ctypes.c_size_t,
        ]
        cls.library.riko_start_chain_fixture.restype = ctypes.c_uint32
        cls.library.riko_start_dynamic_chain_fixture.argtypes = cls.library.riko_start_chain_fixture.argtypes
        cls.library.riko_start_dynamic_chain_fixture.restype = ctypes.c_uint32
        cls.library.riko_notify_module_fixture.argtypes = [ctypes.POINTER(ModuleInitializer), ctypes.c_uint32, ctypes.c_uint32]
        cls.library.riko_notify_module_fixture.restype = ctypes.c_uint32
        cls.library.riko_start_crt_chain_fixture.argtypes = [
            *cls.library.riko_start_chain_fixture.argtypes, ctypes.POINTER(CrtImage),
        ]
        cls.library.riko_start_crt_chain_fixture.restype = ctypes.c_uint32
        cls.library.riko_start_process_fixture.argtypes = [
            *cls.library.riko_start_chain_fixture.argtypes, ctypes.POINTER(ProcessInput),
        ]
        cls.library.riko_start_process_fixture.restype = ctypes.c_uint32
        cls.library.riko_start_threaded_fixture.argtypes = [
            *cls.library.riko_start_mapped_fixture.argtypes, ctypes.c_size_t,
        ]
        cls.library.riko_start_threaded_fixture.restype = ctypes.c_uint32
        cls.library.riko_start_crt_stream_fixture.argtypes = [*([ctypes.c_size_t] * 8), STREAM_CLEANUP]
        cls.library.riko_start_crt_stream_fixture.restype = ctypes.c_uint32
        cls.library.riko_probe_guest_thread.argtypes = []
        cls.library.riko_probe_guest_thread.restype = ctypes.c_uint32
        cls.library.riko_probe_critical_section.argtypes = []
        cls.library.riko_probe_critical_section.restype = ctypes.c_uint32
        cls.library.riko_probe_condition_variable.argtypes = []
        cls.library.riko_probe_condition_variable.restype = ctypes.c_uint32
        cls.library.riko_probe_static_tls_layout.argtypes = []
        cls.library.riko_probe_static_tls_layout.restype = ctypes.c_uint32
        if sys.platform == "linux":
            cls.library.riko_start_static_tls_fixture.argtypes = [
                ctypes.c_size_t, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t), ctypes.c_size_t,
                ctypes.c_void_p, *([ctypes.c_size_t] * 5),
            ]
            cls.library.riko_start_static_tls_fixture.restype = ctypes.c_uint32
            cls.library.riko_start_static_tls_chain_fixture.argtypes = [
                *cls.library.riko_start_chain_fixture.argtypes, ctypes.POINTER(TlsInput), ctypes.c_size_t, ctypes.POINTER(CrtImage),
            ]
            cls.library.riko_start_static_tls_chain_fixture.restype = ctypes.c_uint32
        cls.library.riko_fixture_factory_export.argtypes = []
        cls.library.riko_fixture_factory_export.restype = ctypes.c_size_t
        cls.library.riko_fixture_graphics_export.argtypes = []
        cls.library.riko_fixture_graphics_export.restype = ctypes.c_size_t
        cls.library.riko_start_storage_fixture.argtypes = [
            ctypes.c_size_t, ctypes.c_size_t, HOST, FILE_HOST, *([ctypes.c_size_t] * 4),
        ]
        cls.library.riko_start_storage_fixture.restype = ctypes.c_uint32
        cls.library.riko_start_dynamic_storage_fixture.argtypes = [
            *cls.library.riko_start_storage_fixture.argtypes, ctypes.POINTER(ctypes.c_size_t), ctypes.c_size_t,
            ctypes.POINTER(CrtImage),
        ]
        cls.library.riko_start_dynamic_storage_fixture.restype = ctypes.c_uint32
        cls.library.riko_start_crt_fixture.argtypes = [ctypes.c_size_t] * 8
        cls.library.riko_start_crt_fixture.restype = ctypes.c_uint32
        cls.library.riko_copy_unwind_stack_fixture.argtypes = [ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t]
        cls.library.riko_copy_unwind_stack_fixture.restype = ctypes.c_uint32
        cls.library.riko_start_unwind_fixture.argtypes = [FILE_HOST] + [ctypes.c_size_t] * 7
        cls.library.riko_start_unwind_fixture.restype = ctypes.c_uint32

    def run_fixture(self, corrupt=False, invalid_file=False, missing=False, *,
                    expected=b"synthetic Scarlett storage", cancel_decoy=False):
        compressed = zlib.compress(expected)
        if corrupt:
            compressed = compressed[:-1]
        with tempfile.TemporaryDirectory() as directory, ExitStack() as cleanup:
            path = Path(directory) / "fixture.bin"
            if not missing:
                path.write_bytes(b"skip" + compressed)
            region = bytearray(b"!" * len(expected))
            assets = AssetFiles(path.parent)
            handles = set()

            def close(handle):
                if handle in handles:
                    assets.close(handle)
                    handles.remove(handle)

            sources = {}
            queue = StorageQueue(sources, {32: region})
            # Construct the guest request independently of the decoder format string.
            request = bytearray(0x48)
            struct.pack_into("<QQ", request, 0, 1, 32)
            struct.pack_into("<I", request, 0x18, len(region))
            struct.pack_into("<QQI", request, 0x20, 0xdead if invalid_file else 0, 4, len(compressed))
            events, markers, errors = [], [], []

            @HOST
            def dispatch(event, *args):
                events.append((event, args))
                # ctypes cannot propagate Python exceptions through this C callback.
                try:
                    if event == 0x100:
                        path_bytes = ctypes.string_at(args[0], args[1] * 2)
                        guest_path = path_bytes.decode("utf-16-le").removesuffix("\0")
                        self.assertEqual(guest_path, "D:\\fixture.bin")
                        if missing:
                            with self.assertRaises(FileNotFoundError):
                                assets.open(guest_path)
                            return 0x80070002
                        handle = assets.open(guest_path)
                        handles.add(handle)
                        cleanup.callback(close, handle)
                        sources[handle] = assets.storage_source(handle)
                        ctypes.c_uint32.from_address(args[2]).value = handle
                    elif event == 0x101:
                        self.assertIn(args[0], handles)
                        close(args[0])
                        del sources[args[0]]
                    elif event == 0x18:
                        self.assertEqual(args[1], 0x48)
                        record = ctypes.string_at(args[0], args[1])
                        self.assertEqual(record[:0x20], request[:0x20])
                        expected_tail = bytearray(request[0x28:])
                        if cancel_decoy and not any(op == 0x38 for op, _ in events):
                            struct.pack_into("<Q", expected_tail, 0, 1 << 40)
                            struct.pack_into("<Q", expected_tail, 0x10, 0xa5)
                        self.assertEqual(record[0x28:], expected_tail)
                        self.assertIn(struct.unpack_from("<Q", record, 0x20)[0], handles)
                        queue.enqueue_request(record)
                    elif event == 0x38:
                        self.assertTrue(cancel_decoy)
                        self.assertEqual(args[:2], (0xf0, 0xa0))
                        canceled = queue.cancel_requests_with_tag(args[0], args[1])
                        self.assertEqual(canceled, 1)
                        ctypes.c_uint32.from_address(args[2]).value = canceled
                    elif event == 0x20:
                        marker = queue.enqueue_status()
                        self.assertEqual(marker.hresult, E_PENDING)
                        self.assertEqual(region, b"!" * len(expected))
                        markers.append(marker)
                    elif event == 0x30:
                        self.assertEqual(bool(handles), not invalid_file)
                        queue.submit()
                        return markers[0].hresult
                    elif event not in (1, 2, 3):
                        self.fail(f"Unexpected fixture operation {event:#x}")
                    return S_OK
                except Exception as exc:
                    errors.append(exc)
                    return 0x80004005

            record = (ctypes.c_uint8 * 0x48).from_buffer_copy(request)
            launch = self.library.riko_run_cancel_fixture if cancel_decoy else self.library.riko_run_fixture
            result = launch(dispatch, record)
            if errors:
                raise errors[0]
            expected_events = [1, 2, 3, 0x100]
            if invalid_file:
                expected_events += [0x101, 0x20, 0x30]
            elif not missing:
                if cancel_decoy:
                    expected_events += [0x18, 0x38]
                expected_events += [0x18, 0x20, 0x30, 0x101]
            self.assertEqual([event for event, _ in events], expected_events)
            self.assertFalse(handles)
            self.assertEqual(events[0][1], (1, 0, 0, 0, 0, 0))
            self.assertEqual(events[1][1], events[0][1])
            self.assertEqual(events[2][1], ABI_ARGS)
            expected_result = (0x80070002 if missing else E_INVALIDARG if invalid_file
                               else E_INVALIDDATA if corrupt else S_OK)
            self.assertEqual(result, expected_result)
            self.assertEqual(region, expected if result == S_OK else b"!" * len(expected))
            return bytes(region)

    def test_native_queue_cancels_pending_tag_and_reuses_slot(self):
        self.run_fixture(cancel_decoy=True)

    def test_guest_tls_and_storage(self):
        self.run_fixture()

    def test_corrupt_stream_reports_failure_without_writing(self):
        self.run_fixture(corrupt=True)

    def test_storage_rejects_unknown_file_object(self):
        self.run_fixture(invalid_file=True)

    def test_storage_open_failure_does_not_queue(self):
        self.run_fixture(missing=True)

    def test_explicit_win64_to_sysv_register_and_stack_arguments(self):
        self.assertEqual(self.library.riko_probe_sysv(), 0x7654321)

    def test_win32_host_identity_counter_and_thread_local_error(self):
        self.assertEqual(self.library.riko_probe_win32(), 1)
        self.assertEqual(self.library.riko_win32_export(99), 0)

    def test_execute_mapped_pe_with_tls_and_bound_import(self):
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory) / "native-test.exe"
            source = make_fixture()
            file.write_bytes(source)
            image, mapped = map_image(file)
            expected_permissions = [(0, 4096, READ), (4096, 4096, READ | EXECUTE),
                                    (8192, 4096, READ | WRITE)]
            self.assertEqual(list(page_permissions(image)), expected_permissions)
            bad = replace(image.sections[0], flags=image.sections[0].flags | 0x80000000)
            with self.assertRaisesRegex(ValueError, "Writable executable"):
                tuple(page_permissions(replace(image, sections=(bad, image.sections[1]))))
            with self.assertRaisesRegex(ValueError, "Invalid PE code target"):
                check_code_targets(image, 0x2000)
            check_code_targets(image, image.entry, *image.tls.callbacks)
            exports = win32_bindings(self.library.riko_win32_export)
            exports["fixture.dll", "Hash"] = self.library.riko_fixture_import()
            bindings = resolve_imports(image.imports, exports)
            self.assertEqual(install_tls(mapped, image.tls, 9), b"seed\0\0")

            def prepare(base):
                patch_image(mapped, image, base, bindings)
                self.assertEqual(struct.unpack_from("<QQ", mapped, 0x20f0), (base + 0x1000, base + 0x1020))

            array = (ctypes.c_size_t * len(image.tls.callbacks))(*image.tls.callbacks)
            with load_fixture(image, mapped, prepare) as base:
                result = self.library.riko_start_mapped_fixture(
                    base, image.entry, array, len(array), FILE_HOST(), 0x2000, 0x200,
                )
                self.assertEqual(result, 45 ^ 0x13572468)
                self.assertEqual(ctypes.c_uint32.from_address(base + 0x2008).value, os.getpid())
                self.assertEqual(ctypes.c_uint32.from_address(base + 0x2020).value, 9)
            self.assertEqual(file.read_bytes(), source)

    def test_static_tls_layout_preserves_alignment_and_isolation(self):
        self.assertEqual(self.library.riko_probe_static_tls_layout(), 1)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "static-tls.exe"
            source = bytearray(make_static_tls_fixture())
            path.write_bytes(source)
            image, mapped = map_image(path)
            self.assertEqual(image.tls.alignment, 64)
            self.assertEqual(install_tls(mapped, image.tls, 9), b"seed\0\0")
            struct.pack_into("<I", source, 0x4e4, 15 << 20)
            path.write_bytes(source)
            with self.assertRaisesRegex(ValueError, "Invalid PE TLS alignment"):
                map_image(path)

    @unittest.skipUnless(sys.platform == "linux", "Linux AMD64 GS backend")
    def test_static_pe_tls_uses_gs_and_restores_it_on_two_workers(self):
        # A nonzero host GS base checks restoration, not just clearing the register.
        libc = ctypes.CDLL(None, use_errno=True)
        syscall = libc.syscall
        syscall.restype = ctypes.c_long

        def gs_call(operation, address):
            self.assertEqual(syscall(ctypes.c_long(158), ctypes.c_long(operation), address), 0,
                             os.strerror(ctypes.get_errno()))

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "static-tls.exe"
            path.write_bytes(make_static_tls_fixture())
            image, mapped = map_image(path)
            check_code_targets(image, image.entry, *image.tls.callbacks)
            exports = win32_bindings(self.library.riko_win32_export)
            exports["fixture.dll", "Hash"] = self.library.riko_fixture_import()
            bindings = resolve_imports(image.imports, exports)
            callbacks = (ctypes.c_size_t * len(image.tls.callbacks))(*image.tls.callbacks)
            slot = 9
            initialized = []

            def prepare(base):
                patch_image(mapped, image, base, bindings)
                initialized.append(install_tls(mapped, image.tls, slot))

            with load_fixture(image, mapped, prepare) as base:
                template = ctypes.create_string_buffer(initialized[0])
                ready = threading.Barrier(2, timeout=10)

                def run():
                    old_gs = ctypes.c_size_t()
                    gs_call(0x1004, ctypes.byref(old_gs))
                    host = ctypes.create_string_buffer(128)
                    host_address = ctypes.addressof(host)
                    gs_call(0x1001, ctypes.c_size_t(host_address))
                    try:
                        ready.wait()
                        result = self.library.riko_start_static_tls_fixture(
                            base, image.entry, callbacks, len(callbacks), template, len(initialized[0]),
                            slot, image.tls.alignment, 0x2000, 0x200,
                        )
                        restored = ctypes.c_size_t()
                        gs_call(0x1004, ctypes.byref(restored))
                        self.assertEqual(restored.value, host_address)
                        return result
                    finally:
                        gs_call(0x1001, old_gs)

                with ThreadPoolExecutor(max_workers=2) as workers:
                    results = [workers.submit(run) for _ in range(2)]
                    self.assertEqual([future.result(timeout=15) for future in results],
                                     [int.from_bytes(b"seed", "little")] * 2)
                self.assertEqual(template.raw[:len(initialized[0])], b"seed\0\0")

    @unittest.skipUnless(sys.platform == "linux", "Linux AMD64 GS base required")
    def test_library_and_exe_use_distinct_slots_before_entry(self):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as stack:
            root = Path(directory)
            exports = {("fixture.dll", "Hash"): self.library.riko_fixture_import()}
            exports.update(win32_bindings(self.library.riko_win32_export))
            fixtures, templates, tls_inputs = [], [], []
            for slot, name in ((9, "dependency.dll"), (2, "main.exe")):
                data = bytearray(make_static_tls_fixture())
                if name.endswith(".dll"):
                    data[0x97] |= 0x20  # IMAGE_FILE_DLL in the fixture COFF header.
                path = root / name
                path.write_bytes(data)
                image, mapped = (map_library if name.endswith(".dll") else map_image)(path)
                check_code_targets(image, image.entry, *image.tls.callbacks)
                bindings = resolve_imports(image.imports, exports)
                prepared = []

                def prepare(base):
                    patch_image(mapped, image, base, bindings)
                    prepared.append(install_tls(mapped, image.tls, slot))

                base = stack.enter_context(load_fixture(image, mapped, prepare))
                callbacks = (ctypes.c_size_t * len(image.tls.callbacks))(*image.tls.callbacks)
                fixtures.append((base, image.entry, callbacks, len(callbacks), 0x2000, 0x200))
                # Simulate a distinct initialized TLS value for each module.
                contents = b"lib!" + prepared[0][4:] if slot == 9 else prepared[0]
                templates.append(ctypes.create_string_buffer(contents))
                tls_inputs.append(TlsInput(ctypes.addressof(templates[-1]), len(contents), slot, image.tls.alignment))
            dlls = (ModuleInitializer * 1)(ModuleInitializer(*fixtures[0]))
            base, entry, callbacks, count, rva, size = fixtures[1]
            inputs = (TlsInput * 2)(*tls_inputs)
            crt = (CrtImage * 2)(CrtImage(0x1000, 0x200, 0x2000, 0), CrtImage(0x1000, 0x200, 0x2000, 0))
            args = (base, entry, callbacks, count, FILE_HOST(), rva, size, dlls, len(dlls), inputs, len(inputs), crt)
            self.assertEqual(self.library.riko_start_static_tls_chain_fixture(*args), int.from_bytes(b"seed", "little"))
            inputs[1].slot = inputs[0].slot
            self.assertEqual(self.library.riko_start_static_tls_chain_fixture(*args), 0x80070057)

    def test_mapped_pe_submits_through_factory_and_file_import(self):
        self.run_mapped_storage()

    def test_mapped_pe_reserves_and_streams_across_xmem_pages(self):
        self.run_mapped_storage(physical=True)

    def test_mapped_storage_close_drains_pending_requests_before_closing(self):
        self.run_mapped_storage(explicit_close=True)

    def test_mapped_startup_stops_before_storage_on_dll_attach_failure(self):
        self.run_mapped_storage(dynamic=True, fail_attach=True)

    def test_mapped_startup_rolls_back_dlls_when_crt_initialization_fails(self):
        self.run_mapped_storage(dynamic=True, fail_crt=True)

    def test_mapped_startup_rejects_missing_transitive_export_before_mapping(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "startup.dll"
            path.write_bytes(make_initialized_library(depends=True, dynamic=True))
            root, root_data = map_library(path)
            with self.assertRaisesRegex(ValueError, "fixture.dll.*unregistered"):
                with load_fixture_libraries((("startup.dll", root, root_data),)):
                    self.fail("Mapped an incomplete DLL graph")
            path.write_bytes(make_initialized_library(dynamic=True))
            leaf, leaf_data = map_library(path)
            leaf = replace(leaf, exports={})
            with self.assertRaisesRegex(ValueError, "fixture.dll!Hash.*no direct export"):
                with load_fixture_libraries((("startup.dll", root, root_data), ("fixture.dll", leaf, leaf_data))):
                    self.fail("Mapped a DLL graph with an unresolved import")

    def run_mapped_storage(self, *, physical=False, explicit_close=False, dynamic=False, fail_attach=False,
                           expected=b"only", graphics=None, invalid_descriptor=False, fail_crt=False,
                           expected_graphics_result=S_OK):
        destination_rva = 0x2700 if dynamic else 0x23e8
        writable_size = 0xa00 if dynamic else 0x800
        self.assertTrue(0 < len(expected) <= (0x300 if dynamic else 4))
        if physical:
            self.assertEqual(len(expected), 4)
        self.assertFalse(dynamic and (physical or explicit_close))
        self.assertFalse((fail_attach or fail_crt) and not dynamic)
        self.assertFalse(graphics is not None and not dynamic)
        with tempfile.TemporaryDirectory() as directory, ExitStack() as stack:
            root = Path(directory)
            fixture = root / "storage-test.exe"
            file_imports = (FILE_SYMBOLS[2], FILE_SYMBOLS[4]) if explicit_close else ()
            dynamic_imports = (DYNAMIC_MODULE_SYMBOLS[1], MODULE_SYMBOLS[2], MODULE_HANDLE_EX_W) if dynamic else ()
            fixture.write_bytes(make_storage_fixture(
                PHYSICAL_SYMBOLS if physical else (), explicit_close=explicit_close,
                file_imports=file_imports, dynamic_imports=dynamic_imports,
                graphics_width=graphics.index_width if graphics is not None else 0,
                invalid_descriptor=invalid_descriptor, fail_crt=fail_crt,
            ))
            asset = root / "fixture.bin"
            asset.write_bytes(b"read " + expected)
            assets = AssetFiles(root)
            image, mapped = map_image(fixture)
            check_code_targets(image, image.entry)
            if dynamic:
                check_code_targets(image, *image.tls.callbacks, 0x1010, 0x1030)
                main_tls = (ctypes.c_size_t * len(image.tls.callbacks))(*image.tls.callbacks)
                code = next(section for section in image.sections if section.name == ".text")
                data = next(section for section in image.sections if section.name == ".data")
                self.assertTrue(data.rva <= 0x2028 and 0x2030 <= data.rva + data.virtual_size)
                crt = CrtImage(code.rva, min(code.virtual_size, code.raw_size), 0x2028, 8)
            self.assertTrue(all(item.iat_rva + 8 <= destination_rva or
                                destination_rva + len(expected) <= item.iat_rva for item in image.imports))
            exports = {STORAGE_FACTORY_IMPORT: self.library.riko_fixture_factory_export()}
            if graphics is not None:
                exports[GRAPHICS_FIXTURE_IMPORT] = self.library.riko_fixture_graphics_export()
            if physical or explicit_close or dynamic:
                exports.update(win32_bindings(self.library.riko_win32_export, xmem=physical,
                                              files=explicit_close, modules=dynamic, crt=dynamic))
            bindings = resolve_imports(image.imports, exports)
            handles, events, errors = set(), [], []
            sources, buffers, markers = {}, {}, []
            pages = PageMemory(max_reserved=2, max_resident=2) if physical else None
            queue = StorageQueue(sources, buffers, capacity=2, pages=pages)
            output_data = []
            page_calls = []
            file_events = []
            win32_handles = set()

            @FILE_HOST
            def dispatch_files(operation, parameters, count, error_out):
                try:
                    args = parameters[:count]
                    file_events.append(operation)
                    file_calls.set_error = lambda value: error_out.__setitem__(0, value)
                    if operation == DUPLICATE_ASSET_CALL:
                        handle = file_calls.duplicate_asset(*args)
                        if handle != INVALID_HANDLE:
                            win32_handles.add(handle)
                        return handle
                    result = file_calls.exports[FILE_SYMBOLS[operation - 7]](*args)
                    if operation == 11 and result:
                        win32_handles.remove(args[0])
                    return result
                except Exception as exc:
                    errors.append(exc)
                    error_out[0] = 87
                    return INVALID_HANDLE if operation == DUPLICATE_ASSET_CALL else 0

            @FILE_HOST
            def dispatch_pages(operation, parameters, count, error_out):
                try:
                    args = parameters[:count]
                    page_calls.append(operation)
                    export = PHYSICAL_SYMBOLS[operation - 26]
                    value = physical_calls.exports[export](*args)
                    if operation == 26 and value:
                        ids = struct.unpack_from("<QQ", rw, 0x310)
                        self.assertEqual(pages.usage(), (2, 0))
                        pages.map_list(args[-1], ids)
                    return value
                except Exception as exc:
                    errors.append(exc)
                    error_out[0] = 87
                    return 0


            @HOST
            def dispatch(event, *args):
                events.append(event)
                try:
                    if event == 0x100:
                        guest_path = ctypes.string_at(args[0], args[1] * 2).decode("utf-16-le").removesuffix("\0")
                        handle = assets.open(guest_path)
                        handles.add(handle)
                        sources[handle] = assets.storage_source(handle)
                        ctypes.c_uint32.from_address(args[2]).value = handle
                    elif event == 0x101:
                        self.assertIn(args[0], handles)
                        assets.close(args[0])
                        handles.remove(args[0])
                        del sources[args[0]]
                    elif event == 0x18:
                        queue.enqueue_request(ctypes.string_at(args[0], args[1]))
                    elif event == 0x20:
                        markers.append(queue.enqueue_status())
                        if physical:
                            self.assertEqual(pages.usage(), (2, 0))
                        else:
                            self.assertEqual(bytes(region), b"!" * len(expected))
                    elif event == 0x30:
                        self.assertEqual(len(handles), 1)
                        queue.submit()
                        if physical and markers[0].hresult == S_OK:
                            first, second = struct.unpack_from("<QQ", rw, 0x310)
                            output_data.append(pages.read_page(first)[-2:] + pages.read_page(second)[:2])
                        return markers[0].hresult
                    else:
                        self.fail(f"Unexpected event {event}")
                    return S_OK
                except Exception as exc:
                    errors.append(exc)
                    return 0x80004005

            try:
                with load_fixture(image, mapped, lambda base: patch_image(mapped, image, base, bindings)) as base:
                    ctypes.c_uint64.from_address(base + 0x2348).value = 0xffff
                    desc = struct.pack("<QHb5xQQ", 0, 2, 0, 0, 1)
                    ctypes.memmove(base + 0x2380, desc, len(desc))
                    request = bytearray(0x48)
                    destination = base + destination_rva
                    region = (ctypes.c_uint8 * len(expected)).from_address(destination)
                    region[:] = b"!" * len(expected)
                    buffers[destination] = region
                    if physical:
                        rw = (ctypes.c_uint8 * 0x800).from_address(base + 0x2000)
                        physical_calls = PhysicalCalls(rw, base + 0x2000, pages)
                        struct.pack_into("<Q", rw, 0x300, 2)
                        struct.pack_into("<QQQ", request, 0, PAGE_DESTINATION, base + 0x2310, PAGE_SIZE - 2)
                    else:
                        struct.pack_into("<Q", request, 8, destination)
                    struct.pack_into("<I", request, 0x18, len(expected))
                    struct.pack_into("<QI", request, 0x28, 5, len(expected))
                    ctypes.memmove(base + 0x23a0, bytes(request), len(request))
                    host = dispatch_pages if physical else FILE_HOST()
                    launch = self.library.riko_start_storage_fixture
                    tls_args = ()
                    if dynamic:
                        libraries, initializers, tls_arrays = [], {}, []
                        for name, depends in (("startup.dll", True), ("fixture.dll", False)):
                            path = root / name
                            path.write_bytes(make_initialized_library(depends=depends, dynamic=True,
                                                                       fail=depends and fail_attach))
                            dll, dll_data = map_library(path)
                            check_code_targets(dll, dll.entry, *dll.tls.callbacks, dll.exports["Hash"].rva)
                            libraries.append((name, dll, dll_data))
                        startup_modules = stack.enter_context(load_fixture_libraries(libraries))
                        for module in startup_modules:
                            dll, dll_base = module.image, module.base
                            tls = (ctypes.c_size_t * len(dll.tls.callbacks))(*dll.tls.callbacks)
                            tls_arrays.append(tls)
                            initializers[dll_base] = ModuleInitializer(
                                dll_base, dll.entry, tls, len(tls), 0x2000, 0x200)
                        strings = (ctypes.c_ubyte * 0x200).from_address(base + 0x3000)
                        module_errors, notifications = [], []
                        crt_at_detach = []
                        graphics_at_detach = []

                        def notify(module, reason, terminating):
                            notifications.append((module.name, reason, terminating))
                            if reason == 0:
                                crt_at_detach.append(ctypes.string_at(base + 0x2030, 2))
                                if graphics is not None:
                                    graphics_at_detach.append(graphics.result)
                            return self.library.riko_notify_module_fixture(
                                ctypes.byref(initializers[module.base]), reason, terminating,
                            )

                        modules = ModuleCalls(
                            LoadedModule("storage-test.exe", base, image), (),
                            ((base + 0x3000, strings),), module_errors.append,
                            dynamic=startup_modules, notify=notify,
                            writable=((base + 0x2330, (ctypes.c_uint8 * 8).from_address(base + 0x2330)),),
                        )

                        @FILE_HOST
                        def storage_modules(operation, parameters, count, error_out):
                            try:
                                if operation == GRAPHICS_FIXTURE_CALL:
                                    if graphics is None or count != 4 or len(markers) != 1 or markers[0].hresult != S_OK:
                                        return E_INVALIDARG
                                    return graphics.invoke(*parameters[:count], bytes(region))
                                module_errors.clear()
                                result = modules.invoke(operation, parameters[:count])
                                if module_errors:
                                    error_out[0] = module_errors[-1]
                                return result
                            except Exception as error:
                                errors.append(error)
                                return E_INVALIDDATA if operation == GRAPHICS_FIXTURE_CALL else 0

                        host = storage_modules
                        launch = self.library.riko_start_dynamic_storage_fixture
                        tls_args = (main_tls, len(main_tls), ctypes.byref(crt))
                    if explicit_close:
                        writable = (ctypes.c_uint8 * 0x800).from_address(base + 0x2000)
                        file_calls = FileCalls(assets, writable, base + 0x2000, lambda _: None)
                        host = dispatch_files
                    rc = launch(
                        base, image.entry, dispatch, host,
                        0x3000, 0x3040, 0x2000, writable_size, *tls_args,
                    )
                    if errors:
                        raise errors[0]
                    if fail_attach:
                        self.assertEqual(rc, 0x8007045a)
                        self.assertEqual(notifications, [
                            ("fixture.dll", 1, False), ("startup.dll", 1, False),
                            ("startup.dll", 0, False), ("fixture.dll", 0, False),
                        ])
                        self.assertFalse(modules.references)
                        self.assertFalse(handles or markers)
                        self.assertEqual(events, [])
                        self.assertEqual(bytes(region), b"!" * len(expected))
                        self.assertEqual(asset.read_bytes(), b"read " + expected)
                        return None
                    if fail_crt:
                        self.assertEqual(rc, STARTUP_CRT_FAILURE)
                        self.assertEqual(notifications, [
                            ("fixture.dll", 1, False), ("startup.dll", 1, False),
                            ("startup.dll", 0, True), ("fixture.dll", 0, True),
                        ])
                        self.assertEqual(crt_at_detach, [bytes(2), bytes(2)])
                        self.assertFalse(modules.references or handles or markers or events)
                        self.assertEqual(bytes(region), b"!" * len(expected))
                        return None
                    self.assertEqual(rc, expected_graphics_result)
                    if graphics is not None:
                        self.assertEqual(graphics_at_detach, [expected_graphics_result] * 2)
                    output = ctypes.string_at(base + 0x2340, 32)
                    bad_pointer, no_interface, rejected, factory, file = struct.unpack("<IIQQQ", output)
                    self.assertEqual((bad_pointer, no_interface, rejected), (E_INVALIDARG, 0x80004002, 0))
                    unknown, query_rc, release_count, bad_size, configured, late = struct.unpack(
                        "<QIIIII", ctypes.string_at(base + 0x22c8, 28),
                    )
                    self.assertEqual((unknown, query_rc, release_count), (factory, S_OK, 1))
                    self.assertEqual((bad_size, configured, late), (E_INVALIDARG, S_OK, 0x80004005))
                    for record, pointer in ((0x2240, file),
                                            (0x2258, ctypes.c_uint64.from_address(base + 0x2360).value),
                                            (0x2270, ctypes.c_uint64.from_address(base + 0x2368).value)):
                        accepted, result, remaining, rejected = struct.unpack(
                            "<QIIQ", ctypes.string_at(base + record, 24),
                        )
                        self.assertEqual((accepted, result, remaining, rejected), (pointer, S_OK, 1, 0))
                    self.assertEqual(struct.unpack("<III", ctypes.string_at(base + 0x2288, 12)),
                                     (0x80004002,) * 3)
                    self.assertTrue(factory and file)
                    self.assertEqual(ctypes.c_uint32.from_address(base + 0x2370).value, 0 if explicit_close else 1)
                    if physical:
                        self.assertEqual(struct.unpack_from("<II", rw, 0x308), (0, 1))
                        self.assertEqual(struct.unpack_from("<II", rw, 0x320), (1, 0))
                        self.assertEqual(page_calls, [26, 27, 27])
                        self.assertEqual(output_data, [expected])
                        self.assertEqual(pages.usage(), (0, 0))
                    else:
                        bytes_for_graphics = bytes(region)
                        self.assertEqual(bytes_for_graphics, expected)
                    if dynamic:
                        self.assertEqual(ctypes.c_uint32.from_address(base + 0x2000).value, 45)
                        self.assertEqual(crt_at_detach, [b"\x01\x01"] * 2)
                        self.assertFalse(modules.references)
                        self.assertEqual(notifications, [
                            ("fixture.dll", 1, False), ("startup.dll", 1, False),
                            ("startup.dll", 0, True), ("fixture.dll", 0, True),
                        ])
                        for module in startup_modules:
                            counts = ctypes.string_at(module.base + 0x2018, 8)
                            self.assertEqual(struct.unpack("<II", counts), (1, 1))
                    self.assertEqual(events, [0x100, 0x18, 0x20, 0x30, 0x101])
                    if explicit_close:
                        alias, size, queried, closed, invalid = struct.unpack(
                            "<QQIIQ", ctypes.string_at(base + 0x2210, 32),
                        )
                        self.assertNotIn(alias, (0, INVALID_HANDLE))
                        self.assertEqual((size, queried, closed, invalid), (5 + len(expected), 1, 1, INVALID_HANDLE))
                        self.assertEqual(file_events, [DUPLICATE_ASSET_CALL, 9, 11])
                        self.assertFalse(win32_handles)

                    empty = (ctypes.c_size_t * 0)()
                    self.assertEqual(self.library.riko_start_mapped_fixture(
                        base, image.entry, empty, 0, FILE_HOST(), 0x2000, 0x800,
                    ), 0x8007045a if dynamic else 0x80004001)
                    self.assertFalse(handles)
            finally:
                for handle in handles | win32_handles:
                    assets.close(handle)
            self.assertEqual(asset.read_bytes(), b"read " + expected)
            return expected if physical else bytes_for_graphics

    def test_threaded_pe_uses_stack_tls_and_heap_through_imports(self):
        names = {"GetCurrentThreadId", "GetLastError", "QueryPerformanceFrequency"}
        imports = THREAD_SYMBOLS + TIME_SYMBOLS + WIN32_CLOCK_SYMBOLS + XMEM_SYMBOLS + tuple(key for key in WIN32_SYMBOLS if key[1] in names)
        with tempfile.TemporaryDirectory() as directory:
            fixture = Path(directory) / "thread-test.exe"
            fixture.write_bytes(make_thread_fixture(imports))
            image, mapped = map_image(fixture)
            check_code_targets(image, image.entry, *image.tls.callbacks)
            exports = win32_bindings(self.library.riko_win32_export, thread=True, xmem=True)
            bindings = resolve_imports(image.imports, exports)
            callbacks = (ctypes.c_size_t * len(image.tls.callbacks))(*image.tls.callbacks)
            install_tls(mapped, image.tls, 9)
            with load_fixture(image, mapped, lambda base: patch_image(mapped, image, base, bindings)) as base:
                args = base, image.entry, callbacks, len(callbacks), FILE_HOST(), 0x2000, 0x800
                self.assertEqual(self.library.riko_start_threaded_fixture(*args, 0), E_INVALIDARG)
                started = time.monotonic()
                self.assertEqual(self.library.riko_start_threaded_fixture(*args, 1024 * 1024), S_OK)
                self.assertGreaterEqual(time.monotonic() - started, 0.019)
                observed = ctypes.string_at(base + 0x2340, 44)
                thread, stack, tls, zero, hertz, freed = struct.unpack("<I4xQQQQI", observed)
                self.assertNotEqual(thread, threading.get_native_id())
                self.assertNotEqual(thread, 0)
                self.assertNotEqual(stack, 0)
                self.assertEqual(stack, tls)
                self.assertEqual((zero, hertz, freed), (0, 1_000_000_000, 1))
                ticks, coarse, precise = struct.unpack("<QQQ", ctypes.string_at(base + 0x2370, 24))
                self.assertGreater(ticks, 0)
                expected = 116_444_736_000_000_000 + time.time_ns() // 100
                self.assertLess(abs(expected - coarse), 30_000_000)
                self.assertLess(abs(expected - precise), 30_000_000)
                year, month, dow, day, h, m, second, millis = struct.unpack(
                    "<8H", ctypes.string_at(base + 0x23a0, 16),
                )
                observed_utc = datetime(year, month, day, h, m, second, millis * 1000, tzinfo=timezone.utc)
                self.assertLess(abs((datetime.now(timezone.utc) - observed_utc).total_seconds()), 3)
                self.assertEqual(dow, (observed_utc.weekday() + 1) % 7)
                magic, unsupported, error = struct.unpack("<4s4xQI", ctypes.string_at(base + 0x2388, 20))
                self.assertEqual((magic, unsupported, error), (b"RIKO", 0, 50))
                self.assertEqual(ctypes.c_uint32.from_address(base + 0x2000).value, 45)
        self.assertEqual(self.library.riko_probe_guest_thread(), 1)

    def test_mapped_pe_reserves_commits_and_releases_virtual_memory(self):
        imports = VMEM_SYMBOLS + (CURRENT_PROCESS_SYMBOL, VMEM_QUERY_SYMBOL) + tuple(key for key in WIN32_SYMBOLS
                                      if key[1] == "QueryPerformanceFrequency")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "memory-test.exe"
            path.write_bytes(make_virtual_memory_fixture(imports))
            image, mapped = map_image(path)
            check_code_targets(image, image.entry)
            exports = win32_bindings(self.library.riko_win32_export, vmem=True)
            bindings = resolve_imports(image.imports, exports)
            callbacks = (ctypes.c_size_t * 0)()
            with load_fixture(image, mapped, lambda base: patch_image(mapped, image, base, bindings)) as base:
                result = self.library.riko_start_mapped_fixture(
                    base, image.entry, callbacks, 0, FILE_HOST(), 0x2000, 0x400,
                )
                self.assertEqual(result, S_OK)
                values = struct.unpack("<QQIIQIIQIII", ctypes.string_at(base + 0x2340, 60))
                reserved, committed, *observed = values
                self.assertNotEqual(reserved, 0)
                self.assertEqual(reserved % 65536, 0)
                self.assertEqual(committed, reserved + 4096)
                self.assertEqual(observed, [0, 1, 1_000_000_000, 1, 0, 0, 0, 1, 0])
                fmt = "<QQIIQIIII"
                reserve_info = struct.unpack(fmt, ctypes.string_at(base + 0x2380, 48))
                commit_info = struct.unpack(fmt, ctypes.string_at(base + 0x23b0, 48))
                self.assertEqual(reserve_info, (reserved, reserved, 4, 0, 8192, 0x2000, 0, 0x20000, 0))
                self.assertEqual(commit_info, (committed, reserved, 4, 0, 4096, 0x1000, 4, 0x20000, 0))
                self.assertEqual(ctypes.c_uint32.from_address(base + 0x237c).value, 48)
                self.assertEqual(struct.unpack("<II", ctypes.string_at(base + 0x23e0, 8)), (48, 0))

    def test_fls_runs_owned_destructors_on_free_and_scope_exit(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "fls.exe"
            path.write_bytes(make_fls_fixture(FLS_SYMBOLS))
            image, mapped = map_image(path)
            check_code_targets(image, image.entry, 0x1200)
            exports = win32_bindings(self.library.riko_win32_export, thread=True)
            bindings = resolve_imports(image.imports, exports)
            with load_fixture(image, mapped, lambda base: patch_image(mapped, image, base, bindings)) as base:
                self.assertEqual(self.library.riko_start_crt_fixture(
                    base, image.entry, 0x1000, 0x400, 0x3000, 0x40, 0x2000, 0x800,
                ), S_OK)
                actual = struct.unpack("<II8xQI4xQIIII8xQI", ctypes.string_at(base + 0x2300, 76))
                self.assertEqual(actual, (0xffffffff, 0, 0, 1, 0x1234, 1, 0, 0, 1, 0x68ac, 2))

    def test_native_crt_walks_initializers_and_owns_heap(self):
        for mode, result, mark in (("ok", 0, 7), ("failure", 23, 3), ("invalid", 22, 0), ("invalid-void", E_INVALIDARG, 3)):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "crt-test.exe"
                path.write_bytes(make_crt_fixture(CRT_SYMBOLS, failure=mode == "failure"))
                image, mapped = map_image(path)
                check_code_targets(image, image.entry, 0x1200, 0x1220, 0x1240)
                bindings = resolve_imports(image.imports, win32_bindings(self.library.riko_win32_export, crt=True))

                def prepare(base):
                    patch_image(mapped, image, base, bindings)
                    second = 0x2000 if mode == "invalid" else 0x1220
                    final = 0x2000 if mode == "invalid-void" else 0x1240
                    struct.pack_into("<QQQQQ", mapped, 0x3000, base + 0x1200, 0,
                                     base + second, 0, base + final)

                with load_fixture(image, mapped, prepare) as base:
                    rc = self.library.riko_start_crt_fixture(
                        base, image.entry, 0x1000, 0x400, 0x3000, 0x40, 0x2000, 0x800,
                    )
                    self.assertEqual(rc, result)
                    self.assertEqual(ctypes.c_uint32.from_address(base + 0x2340).value, mark)
                    if mode == "ok":
                        payload = ctypes.string_at(base + 0x2348, 28)
                        self.assertEqual(struct.unpack("<Q4s4xQI", payload), (0, b"RIKO", 0, 12))

    def test_crt_exit_tables_execute_lifo_and_require_reinitialization(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "crt-exit.exe"
            path.write_bytes(make_crt_exit_fixture(CRT_EXIT_SYMBOLS))
            image, mapped = map_image(path)
            check_code_targets(image, image.entry, 0x1200, 0x1220)
            exports = win32_bindings(self.library.riko_win32_export, crt=True)
            bindings = resolve_imports(image.imports, exports)
            with load_fixture(image, mapped, lambda address: patch_image(mapped, image, address, bindings)) as base:
                rc = self.library.riko_start_crt_fixture(
                    base, image.entry, 0x1000, 0x400, 0x3000, 0x40, 0x2000, 0x800,
                )
                self.assertEqual(rc, 0)
                self.assertEqual(ctypes.c_uint32.from_address(base + 0x2340).value, 21)
                actual = struct.unpack("<11i", ctypes.string_at(base + 0x2350, 44))
                self.assertEqual(actual, (-1, -1, 0, -1, 0, 0, 0, 0, -1, 0, 0))

    def test_mapped_srw_imports_preserve_ownership_across_timeout(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "srw.exe"
            imports = (*SRW_SYMBOLS, WIN32_SYMBOLS[2])
            path.write_bytes(make_srw_fixture(imports))
            image, mapped = map_image(path)
            check_code_targets(image, image.entry)
            exports = win32_bindings(self.library.riko_win32_export, sync=True)
            bindings = resolve_imports(image.imports, exports)
            callbacks = (ctypes.c_size_t * 0)()
            with load_fixture(image, mapped, lambda address: patch_image(mapped, image, address, bindings)) as base:
                self.assertEqual(self.library.riko_start_mapped_fixture(
                    base, image.entry, callbacks, 0, FILE_HOST(), 0x2000, 0xa00,
                ), 0)
                self.assertEqual(struct.unpack("<8I", ctypes.string_at(base + 0x2340, 32)),
                                 (0, 0, 1460, 0, 0, 1460, 1, 1))

    def test_crt_dll_registers_on_attach_and_executes_on_detach(self):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as stack:
            root = Path(directory)
            exports = win32_bindings(self.library.riko_win32_export, crt=True)
            fixtures = []
            for library in (False, True):
                path = root / ("dependency.dll" if library else "main.exe")
                path.write_bytes(make_crt_exit_fixture(CRT_EXIT_SYMBOLS, library=library))
                image, mapped = (map_library if library else map_image)(path)
                check_code_targets(image, image.entry, 0x1200, 0x1220)
                bindings = resolve_imports(image.imports, exports)
                base = stack.enter_context(load_fixture(
                    image, mapped, lambda address: patch_image(mapped, image, address, bindings),
                ))
                fixtures.append((base, image.entry, (ctypes.c_size_t * 0)(), 0, 0x2000, 0xa00))
            base, entry, callbacks, count, rva, size = fixtures[0]
            dll_base = fixtures[1][0]
            dlls = (ModuleInitializer * 1)(ModuleInitializer(*fixtures[1]))
            crt = (CrtImage * 2)(CrtImage(0x1000, 0x400, 0x3000, 0x200),
                                  CrtImage(0x1000, 0x400, 0x3000, 0x200))
            self.assertEqual(self.library.riko_start_crt_chain_fixture(
                base, entry, callbacks, count, FILE_HOST(), rva, size, dlls, len(dlls), crt,
            ), 0)
            self.assertEqual(ctypes.c_uint32.from_address(base + 0x2340).value, 21)
            self.assertEqual(ctypes.c_uint32.from_address(dll_base + 0x2340).value, 1)
            self.assertEqual(ctypes.c_int32.from_address(dll_base + 0x236c).value, 0)

    def test_crt_process_exit_runs_owned_callbacks_in_reverse_order(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "process-exit.exe"
            path.write_bytes(make_process_exit_fixture((*CRT_PROCESS_EXIT, CRT_SYMBOLS[2])))
            image, mapped = map_image(path)
            check_code_targets(image, image.entry, 0x1200, 0x1220)
            exports = win32_bindings(self.library.riko_win32_export, crt=True)
            bindings = resolve_imports(image.imports, exports)
            with load_fixture(image, mapped, lambda base: patch_image(mapped, image, base, bindings)) as base:
                self.assertEqual(self.library.riko_start_crt_fixture(
                    base, image.entry, 0x1000, 0x400, 0x3000, 0x200, 0x2000, 0xa00,
                ), 0)
                self.assertEqual(struct.unpack("<5i", ctypes.string_at(base + 0x2340, 20)),
                                 (21, 37, 0, 0, -1))

    def test_scoped_cexit_returns_after_draining_owned_callbacks(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "explicit-crt-cleanup.exe"
            imports = (*CRT_PROCESS_EXIT, CRT_SYMBOLS[2], CRT_SCOPED_CEXIT)
            path.write_bytes(make_process_exit_fixture(imports, explicit_cleanup=True))
            image, mapped = map_image(path)
            check_code_targets(image, image.entry, 0x1200, 0x1220)
            exports = win32_bindings(self.library.riko_win32_export, crt=True, crt_cleanup=True)
            bindings = resolve_imports(image.imports, exports)
            with load_fixture(image, mapped, lambda base: patch_image(mapped, image, base, bindings)) as base:
                self.assertEqual(self.library.riko_start_crt_fixture(
                    base, image.entry, 0x1000, 0x400, 0x3000, 0x200, 0x2000, 0xa00,
                ), 0)
                self.assertEqual(struct.unpack("<8i", ctypes.string_at(base + 0x2340, 32)),
                                 (211, 37, 0, 0, -1, 21, 21, 0))

    def test_scoped_cexit_flushes_then_closes_registered_streams_after_callbacks(self):
        from io import BytesIO

        class BrokenStream(BytesIO):
            def flush(self):
                raise OSError(5, "fixture flush error")

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            imports = (*CRT_PROCESS_EXIT, CRT_SYMBOLS[2], CRT_SCOPED_CEXIT)
            image_path = root / "cleanup.exe"
            image_path.write_bytes(make_process_exit_fixture(imports, explicit_cleanup=True))
            image, mapped = map_image(image_path)
            check_code_targets(image, image.entry, 0x1200, 0x1220)
            exports = win32_bindings(self.library.riko_win32_export, crt=True, crt_cleanup=True)
            bindings = resolve_imports(image.imports, exports)
            output = root / "stdout.bin"
            streams = CrtStreams()
            broken = streams.register(BrokenStream())
            buffered = streams.register(output.open("wb", buffering=8192))
            buffered.write(b"owned guest console data")
            self.assertEqual(output.read_bytes(), b"")
            callbacks, errors = [], []

            @STREAM_CLEANUP
            def cleanup():
                callbacks.append(ctypes.c_uint32.from_address(base + 0x2340).value)
                try:
                    streams.close_all()
                    return 0
                except OSError as error:
                    errors.append(error.errno)
                    return error.errno

            with load_fixture(image, mapped, lambda base: patch_image(mapped, image, base, bindings)) as base:
                self.assertEqual(self.library.riko_start_crt_stream_fixture(
                    base, image.entry, 0x1000, 0x400, 0x3000, 0x200, 0x2000, 0xa00, cleanup,
                ), 0)
                self.assertEqual(ctypes.c_int32.from_address(base + 0x2360).value, 5)
            self.assertEqual(callbacks, [21, 21, 211])
            self.assertEqual(errors, [5])
            self.assertTrue(broken.closed and buffered.closed)
            self.assertEqual(output.read_bytes(), b"owned guest console data")

    def test_mapped_calendar_round_trip_and_time64(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "calendar.exe"
            path.write_bytes(make_calendar_fixture((*CALENDAR_SYMBOLS, WIN32_SYMBOLS[2])))
            image, mapped = map_image(path)
            exports = win32_bindings(self.library.riko_win32_export)
            bindings = resolve_imports(image.imports, exports)
            check_code_targets(image, image.entry)
            struct.pack_into("<8H", mapped, 0x2300, 2000, 2, 0, 29, 23, 58, 59, 999)
            struct.pack_into("<8H", mapped, 0x2310, 1900, 2, 0, 29, 0, 0, 0, 0)
            struct.pack_into("<Q", mapped, 0x2358, 123)
            callbacks = (ctypes.c_size_t * 0)()
            with load_fixture(image, mapped, lambda base: patch_image(mapped, image, base, bindings)) as base:
                before = int(time.time())
                self.assertEqual(self.library.riko_start_mapped_fixture(
                    base, image.entry, callbacks, 0, FILE_HOST(), 0x2000, 0xa00,
                ), 0)
                local_year, = struct.unpack("<H", ctypes.string_at(base + 0x2340, 2))
                self.assertEqual(local_year, datetime.now().year)
                ticks, rejected = struct.unpack("<QQ", ctypes.string_at(base + 0x2350, 16))
                moment = datetime(2000, 2, 29, 23, 58, 59, 999000, tzinfo=timezone.utc)
                epoch = datetime(1601, 1, 1, tzinfo=timezone.utc)
                delta = moment - epoch
                self.assertEqual(ticks, (delta.days * 86400 + delta.seconds) * 10_000_000 + 9_990_000)
                self.assertEqual(rejected, 123)
                self.assertEqual(struct.unpack("<8H", ctypes.string_at(base + 0x2360, 16)),
                                 (2000, 2, 2, 29, 23, 58, 59, 999))
                self.assertEqual(struct.unpack("<4I", ctypes.string_at(base + 0x2380, 16)), (1, 1, 0, 87))
                stored, returned, difference = struct.unpack("<qqd", ctypes.string_at(base + 0x2390, 24))
                self.assertEqual(stored, returned)
                self.assertLessEqual(before, returned)
                self.assertLessEqual(returned, int(time.time()))
                self.assertEqual(difference, -float((1 << 63) - 1))

    def test_mapped_context_capture_records_caller_without_a_prologue(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "capture.exe"
            path.write_bytes(make_capture_fixture(UNWIND_CAPTURE))
            image, mapped = map_image(path)
            exports = win32_bindings(self.library.riko_win32_export, unwind=True)
            bindings = resolve_imports(image.imports, exports)
            check_code_targets(image, image.entry)
            callbacks = (ctypes.c_size_t * 0)()
            with load_fixture(image, mapped, lambda base: patch_image(mapped, image, base, bindings)) as base:
                self.assertEqual(self.library.riko_start_mapped_fixture(
                    base, image.entry, callbacks, 0, FILE_HOST(), 0x2000, 0xa00,
                ), S_OK)
                sp, pc, control, flags, rax, rcx, rsp, r10, rip, xmm_lo, xmm_hi = struct.unpack(
                    "<11Q", ctypes.string_at(base + 0x2380, 88),
                )
                self.assertEqual(control & 0xffffffff, 0x10000b)
                self.assertEqual(flags & 3, 3)
                self.assertEqual((rsp, rip, rcx), (sp, pc, sp + 32))
                self.assertEqual((rax, r10), (0x81706f5e4d3c2b1a, 0x8897a6b5c4d3e2f1))
                self.assertEqual((xmm_lo, xmm_hi), (rax, 0))

    def test_guest_integer_conversion_matches_windows_widths_and_end_pointers(self):
        cases = (
            ("strtol", b" \t-0x2af!", 0, "i32", -687, 8, 42),
            ("strtol", b"2147483648tail", 10, "i32", 2147483647, 10, 34),
            ("strtoul", b"-42!", 10, "u32", 4294967254, 3, 42),
            ("strtoul", b"-4294967296!", 10, "u32", 4294967295, 11, 34),
            ("strtoll", b"-9223372036854775808#", 10, "i64", -(1 << 63), 20, 42),
            ("strtoull", b"18446744073709551616tail", 10, "u64", (1 << 64) - 1, 20, 34),
            ("_strtoi64", b"0778", 0, "i64", 63, 3, 42),
            ("_strtoui64", b"Z1!", 36, "u64", 1261, 2, 42),
            ("strtol", b"  +0x", 0, "i32", 0, 0, 42),
            ("strtoul", b"  -!", 10, "u32", 0, 0, 42),
            ("atoi", b"-17tail", None, "i32", -17, None, 42),
            ("atol", b"2147483648", None, "i32", 2147483647, None, 34),
            ("atoll", b"4294967296", None, "i64", 4294967296, None, 42),
        )
        if sys.platform == "win32":
            crt = ctypes.CDLL("ucrtbase")
            crt._errno.restype = ctypes.POINTER(ctypes.c_int32)
            types = {"i32": ctypes.c_int32, "u32": ctypes.c_uint32,
                     "i64": ctypes.c_int64, "u64": ctypes.c_uint64}
            saved_errno = crt._errno()[0]
            try:
                for name, raw, base, width, value, stop, error in cases:
                    oracle = getattr(crt, name)
                    oracle.restype = types[width]
                    oracle.argtypes = [ctypes.c_void_p] if base is None else [
                        ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p), ctypes.c_int32,
                    ]
                    text = ctypes.create_string_buffer(raw)
                    start, end = ctypes.addressof(text), ctypes.c_void_p()
                    crt._errno()[0] = 42
                    result = oracle(start) if base is None else oracle(start, ctypes.byref(end), base)
                    self.assertEqual((result, None if base is None else end.value - start, crt._errno()[0]),
                                     (value, stop, error))
            finally:
                crt._errno()[0] = saved_errno
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "integer.exe"
            path.write_bytes(make_integer_conversion_fixture(
                (*CRT_INTEGER_SYMBOLS, CRT_SYMBOLS[2]), [case[:4] for case in cases],
            ))
            image, mapped = map_image(path)
            bindings = resolve_imports(image.imports, win32_bindings(self.library.riko_win32_export, crt=True))
            check_code_targets(image, image.entry)
            with load_fixture(image, mapped, lambda base: patch_image(mapped, image, base, bindings)) as base:
                self.assertEqual(self.library.riko_start_mapped_fixture(
                    base, image.entry, (ctypes.c_size_t * 0)(), 0, FILE_HOST(), 0x2000, 0xa00,
                ), S_OK)
                for index, (name, raw, _, _, value, stop, error) in enumerate(cases):
                    fields = struct.unpack("<QQI", ctypes.string_at(base + 0x2200 + index * 24, 20))
                    end = 0 if stop is None else base + 0x3000 + index * 32 + stop
                    self.assertEqual(fields, (value & ((1 << 64) - 1), end, error), (name, raw))

    def test_native_math_decomposition_and_nan_use_win64_abi(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "decompose.exe"
            path.write_bytes(make_decompose_math_fixture(CRT_DECOMPOSE_SYMBOLS))
            image, mapped = map_image(path)
            struct.pack_into("<df4xdddd", mapped, 0x2300, -5.25, 3.5, -math.inf, 12.0, math.nan, 5e-324)
            bindings = resolve_imports(image.imports, win32_bindings(self.library.riko_win32_export, crt=True))
            check_code_targets(image, image.entry)
            with load_fixture(image, mapped, lambda base: patch_image(mapped, image, base, bindings)) as base:
                self.assertEqual(self.library.riko_start_mapped_fixture(
                    base, image.entry, (ctypes.c_size_t * 0)(), 0, FILE_HOST(), 0x2000, 0xa00,
                ), S_OK)
                data = ctypes.string_at(base + 0x2360, 80)
                self.assertEqual(struct.unpack_from("<ddff", data), (-5.0, -0.25, 3.0, 0.5))
                self.assertEqual(struct.unpack_from("<dQ", data, 24), (-math.inf, 1 << 63))
                self.assertEqual(struct.unpack_from("<i4xd", data, 40), (4, 0.75))
                self.assertEqual(struct.unpack_from("<i4xdII", data, 56), (-1073, 0.5, 1, 0))

    def test_native_narrow_crt_copy_and_search(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "narrow.exe"
            path.write_bytes(make_narrow_string_fixture((*CRT_NARROW_STRING_SYMBOLS, CRT_STRNCAT)))
            image, mapped = map_image(path)
            mapped[0x2300:0x2304] = b"A\xffB\0"
            mapped[0x2308:0x230a] = b"\xff\0"
            mapped[0x2310:0x2312] = b"!\0"
            mapped[0x2320:0x2340] = b"?" * 32
            exports = win32_bindings(self.library.riko_win32_export, crt=True)
            bindings = resolve_imports(image.imports, exports)
            check_code_targets(image, image.entry)
            with load_fixture(image, mapped, lambda base: patch_image(mapped, image, base, bindings)) as base:
                callbacks = (ctypes.c_size_t * 0)()
                self.assertEqual(self.library.riko_start_mapped_fixture(
                    base, image.entry, callbacks, 0, FILE_HOST(), 0x2000, 0xa00,
                ), S_OK)
                self.assertEqual(struct.unpack("<8Q", ctypes.string_at(base + 0x2380, 64)),
                                 (1, base + 0x2301, 0, base + 0x2320,
                                  base + 0x2320, base + 0x2330, base + 0x2338, base + 0x2320))
                self.assertEqual(ctypes.string_at(base + 0x2320, 7), b"A\xffB!A\0?")
                self.assertEqual(ctypes.string_at(base + 0x2330, 8), b"A\xffB\0\0\0??")
                self.assertEqual(ctypes.string_at(base + 0x2338, 4), b"A\xff??")

    def test_mapped_crt_byte_and_utf16_strings(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "strings.exe"
            path.write_bytes(make_string_fixture(CRT_STRING_SYMBOLS))
            image, mapped = map_image(path)
            mapped[0x2300:0x230b] = b"a\xff\0" + bytes(5) + b"a~\0"
            struct.pack_into("<4H", mapped, 0x2310, 0xd800, 0x03a9, 0xd800, 0)
            struct.pack_into("<2H", mapped, 0x2320, 0x0100, 0)
            struct.pack_into("<8H", mapped, 0x2330, *([0xffff] * 8))
            struct.pack_into("<3H", mapped, 0x2340, 0xffff, 0xffff, 0xffff)
            exports = win32_bindings(self.library.riko_win32_export, crt=True)
            bindings = resolve_imports(image.imports, exports)
            check_code_targets(image, image.entry)
            callbacks = (ctypes.c_size_t * 0)()
            with load_fixture(image, mapped, lambda base: patch_image(mapped, image, base, bindings)) as base:
                self.assertEqual(self.library.riko_start_mapped_fixture(
                    base, image.entry, callbacks, 0, FILE_HOST(), 0x2000, 0xa00,
                ), 0)
                values = struct.unpack("<12Q", ctypes.string_at(base + 0x2380, 96))
                self.assertEqual(values, (base + 0x2301, 1, base + 0x2314, 1, 2, 0,
                                          1, 3, base + 0x2330, 2, base + 0x2316, base + 0x2340))
                self.assertEqual(struct.unpack("<8H", ctypes.string_at(base + 0x2330, 16)),
                                 (0xd800, 0x03a9, 0xd800, 0, 0, 0, 0xffff, 0xffff))
                self.assertEqual(struct.unpack("<3H", ctypes.string_at(base + 0x2340, 6)),
                                 (0xd800, 0x03a9, 0xffff))

    def test_mapped_crt_pointer_encoding_roundtrips_null_and_function(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "pointer.exe"
            path.write_bytes(make_pointer_fixture(POINTER_SYMBOLS))
            image, mapped = map_image(path)
            exports = win32_bindings(self.library.riko_win32_export)
            bindings = resolve_imports(image.imports, exports)
            check_code_targets(image, image.entry)
            callbacks = (ctypes.c_size_t * 0)()
            with load_fixture(image, mapped, lambda base: patch_image(mapped, image, base, bindings)) as base:
                self.assertEqual(self.library.riko_start_mapped_fixture(
                    base, image.entry, callbacks, 0, FILE_HOST(), 0x2000, 0xa00,
                ), 0)
                enc_null, null, enc_function, function = struct.unpack("<4Q", ctypes.string_at(base + 0x2340, 32))
                self.assertEqual((null, function), (0, base + 0x1080))
                self.assertNotEqual(enc_null, 0)
                self.assertNotEqual(enc_null, enc_function)

    def test_mapped_crt_processor_queries_use_the_host_capabilities(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "processor.exe"
            path.write_bytes(make_processor_fixture((*PROCESSOR_SYMBOLS, CURRENT_PROCESS_SYMBOL)))
            image, mapped = map_image(path)
            check_code_targets(image, image.entry)
            exports = win32_bindings(self.library.riko_win32_export)
            bindings = resolve_imports(image.imports, exports)
            callbacks = (ctypes.c_size_t * 0)()
            with load_fixture(image, mapped, lambda base: patch_image(mapped, image, base, bindings)) as base:
                self.assertEqual(self.library.riko_start_mapped_fixture(
                    base, image.entry, callbacks, 0, FILE_HOST(), 0x2000, 0xa00,
                ), 0)
                expected_avx2 = (int(ctypes.WinDLL("kernel32").IsProcessorFeaturePresent(40))
                                 if sys.platform == "win32" else
                                 int("avx2" in Path("/proc/cpuinfo").read_text().split()))
                self.assertEqual(struct.unpack("<Q5I", ctypes.string_at(base + 0x2340, 28)), (
                    (1 << 64) - 2, 0, os.getpid(), 1, expected_avx2, 0,
                ))

    def test_mapped_crt_chain_exposes_both_module_headers(self):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as stack:
            root = Path(directory)
            path = root / "dependency.dll"
            path.write_bytes(make_export_library())
            dll, dll_map = map_library(path)
            dll_base = stack.enter_context(load_fixture(
                dll, dll_map, lambda base: patch_image(dll_map, dll, base, ()),
            ))
            path = root / "test.exe"
            path.write_bytes(make_module_unwind_fixture((UNWIND_PC,)))
            exe, mapped = map_image(path)
            check_code_targets(exe, exe.entry)
            exports = win32_bindings(self.library.riko_win32_export, unwind=True)
            bindings = resolve_imports(exe.imports, exports)

            def prepare(base):
                patch_image(mapped, exe, base, bindings)
                struct.pack_into("<QQ", mapped, 0x2320, dll_base + 0x1060, 1)

            base = stack.enter_context(load_fixture(exe, mapped, prepare))
            callbacks = (ctypes.c_size_t * 0)()
            dlls = (ModuleInitializer * 1)(ModuleInitializer(dll_base, dll.entry, callbacks, 0, 0x2000, 0x200))
            images = (CrtImage * 2)(CrtImage(0x1000, 0x200, 0, 0, exe.size),
                                     CrtImage(0x1000, 0x200, 0, 0, dll.size))
            self.assertEqual(self.library.riko_start_crt_chain_fixture(
                base, exe.entry, callbacks, 0, FILE_HOST(), 0x2000, 0xa00, dlls, 1, images,
            ), 0)
            self.assertEqual(struct.unpack("<6Q", ctypes.string_at(base + 0x2340, 48)),
                             (base, base, dll_base, dll_base, 0, 0))

    def test_mapped_stack_limits_and_exception_filter_registration(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "exception-startup.exe"
            path.write_bytes(make_exception_startup_fixture(EXCEPTION_STARTUP_SYMBOLS))
            image, mapped = map_image(path)
            check_code_targets(image, image.entry, 0x1100, 0x1110)
            exports = win32_bindings(self.library.riko_win32_export)
            bindings = resolve_imports(image.imports, exports)
            callbacks = (ctypes.c_size_t * 0)()
            with load_fixture(image, mapped, lambda base: patch_image(mapped, image, base, bindings)) as base:
                for _ in range(2):
                    self.assertEqual(self.library.riko_start_mapped_fixture(
                        base, image.entry, callbacks, 0, FILE_HOST(), 0x2000, 0xa00,
                    ), 0)
                    stack, low, high, *filters = struct.unpack("<7Q", ctypes.string_at(base + 0x2340, 56))
                    self.assertLessEqual(low, stack)
                    self.assertLess(stack, high)
                    self.assertEqual(filters, [0, base + 0x1100, base + 0x1110, 0])

    def test_scoped_unhandled_filter_consumes_owned_exception_pointers(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "unhandled.exe"
            imports = (EXCEPTION_STARTUP_SYMBOLS[1], WIN32_SYMBOLS[2], WIN32_SYMBOLS[3], UNHANDLED_FILTER_SCOPED)
            path.write_bytes(make_unhandled_filter_fixture(imports))
            image, mapped = map_image(path)
            check_code_targets(image, image.entry, 0x1200)
            exports = win32_bindings(self.library.riko_win32_export, unhandled_filter=True)
            bindings = resolve_imports(image.imports, exports)

            def prepare(base):
                patch_image(mapped, image, base, bindings)
                struct.pack_into("<IIQQI", mapped, 0x2200, 0xc0000005, 0, 0, base + image.entry, 1)
                struct.pack_into("<QQ", mapped, 0x23a0, base + 0x2200, base + 0x2500)
                struct.pack_into("<I", mapped, 0x2500 + 48, 0x100003)
                struct.pack_into("<Q", mapped, 0x2500 + 152, base + 0x2100)
                struct.pack_into("<Q", mapped, 0x2500 + 248, base + image.entry)

            with load_fixture(image, mapped, prepare) as base:
                self.assertEqual(self.library.riko_start_crt_fixture(
                    base, image.entry, 0x1000, 0x400, 0x3000, 0x200, 0x2000, 0xa00,
                ), 0)
                dispositions = struct.unpack("<10i", ctypes.string_at(base + 0x2340, 40))
                self.assertEqual(dispositions, (1, 0, -1, 0, 0, 87, 0, 998, 0, 50))
                self.assertEqual(struct.unpack("<II", ctypes.string_at(base + 0x2380, 8)), (0xc0000005, 3))

    def test_joined_pe_worker_shares_process_tls_indices_filter_and_dll_lifetime(self):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as stack:
            root = Path(directory)
            path = root / "notify.dll"
            path.write_bytes(make_thread_notification_library(static_tls=False))
            dll, mapped_dll = map_library(path)
            check_code_targets(dll, dll.entry)
            dll_base = stack.enter_context(load_fixture(
                dll, mapped_dll, lambda base: patch_image(mapped_dll, dll, base, ()),
            ))
            empty = (ctypes.c_size_t * 0)()
            dlls = (ModuleInitializer * 1)(ModuleInitializer(dll_base, dll.entry, empty, 0, 0x2000, 0x200))
            path = root / "worker.exe"
            imports = (*THREAD_SYMBOLS[:4], WIN32_SYMBOLS[1], EXCEPTION_STARTUP_SYMBOLS[1],
                       UNHANDLED_FILTER_SCOPED, GUEST_WORKER)
            path.write_bytes(make_joined_worker_fixture(imports))
            image, mapped = map_image(path)
            check_code_targets(image, image.entry, 0x1200, 0x1300, *image.tls.callbacks)
            exports = win32_bindings(self.library.riko_win32_export, thread=True, guest_worker=True,
                                    unhandled_filter=True)
            bindings = resolve_imports(image.imports, exports)
            self.assertTrue(all(item.iat_rva + 8 <= 0x2800 for item in image.imports))

            def prepare(base):
                patch_image(mapped, image, base, bindings)
                struct.pack_into("<IIQQI", mapped, 0x2280, 0xc0000005, 0, 0, base + 0x1200, 0)
                struct.pack_into("<QQ", mapped, 0x23a0, base + 0x2280, base + 0x2800)
                struct.pack_into("<I", mapped, 0x2800 + 48, 0x100003)
                struct.pack_into("<Q", mapped, 0x2800 + 152, base + 0x2100)
                struct.pack_into("<Q", mapped, 0x2800 + 248, base + 0x1200)

            base = stack.enter_context(load_fixture(image, mapped, prepare))
            library = LoadedModule("notify.dll", dll_base, dll)
            modules = ModuleCalls(LoadedModule("worker.exe", base, image), (library,), (), lambda _: None,
                                  notify=lambda m, reason, end: self.library.riko_notify_module_fixture(
                                      ctypes.byref(dlls[0]), reason, end), thread_events=True)
            modules.invoke(BEGIN_DYNAMIC, ())
            callbacks = (ctypes.c_size_t * len(image.tls.callbacks))(*image.tls.callbacks)
            images = (CrtImage * 2)(CrtImage(0x1000, 0x400, 0x3000, 0x200),
                                    CrtImage(0x1000, 0x200, 0x2000, 0))
            notifications, failures = [], []

            @FILE_HOST
            def dispatch(operation, parameters, count, error_out):
                try:
                    self.assertEqual(count, 0)
                    notifications.append((operation, threading.get_native_id()))
                    self.assertIn(operation, (BEGIN_WORKER, END_WORKER))
                    return modules.invoke(operation, ())
                except Exception as error:
                    failures.append(error)
                    return 0

            self.assertEqual(self.library.riko_start_crt_chain_fixture(
                base, image.entry, callbacks, len(callbacks), dispatch, 0x2000, 0xe00,
                dlls, len(dlls), images,
            ), S_OK)
            if failures:
                raise failures[0]
            self.assertFalse(modules.worker_active)
            parent, worker = struct.unpack("<II", ctypes.string_at(base + 0x2208, 8))
            self.assertNotEqual(parent, worker)
            self.assertEqual(notifications, [(BEGIN_WORKER, worker), (END_WORKER, worker)])
            self.assertEqual(struct.unpack("<4Q", ctypes.string_at(base + 0x2210, 32)),
                             (0x100005678, 0, 0, 0x2233))
            self.assertEqual(ctypes.c_uint32.from_address(base + 0x2230).value, 0)
            self.assertEqual(ctypes.c_uint64.from_address(base + 0x2238).value, base + 0x2200)
            self.assertEqual(ctypes.c_uint32.from_address(base + 0x2240).value, 1)
            self.assertEqual(ctypes.c_uint32.from_address(base + 0x2248).value, 0xc0000005)
            self.assertEqual(ctypes.c_uint64.from_address(base + 0x2260).value, 0)
            self.assertEqual(ctypes.c_uint32.from_address(base + 0x2000).value, 45)
            self.assertEqual(struct.unpack("<4I", ctypes.string_at(dll_base + 0x2010, 16)), (1, 1, 1, 1))

    def test_scoped_disable_thread_library_calls_filters_managed_worker_notifications(self):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as stack:
            root = Path(directory)
            initializers, callbacks, libraries = {}, [], []
            for name, tls in (("plain.dll", False), ("tls.dll", True)):
                path = root / name
                path.write_bytes(make_thread_notification_library(static_tls=tls))
                image, mapped = map_library(path)
                targets = image.tls.callbacks if image.tls else ()
                check_code_targets(image, image.entry, *targets)
                dll = stack.enter_context(load_fixture(image, mapped, lambda base: patch_image(mapped, image, base, ())))
                callbacks.append((ctypes.c_size_t * len(targets))(*targets))
                initializers[dll] = ModuleInitializer(dll, image.entry, callbacks[-1], len(targets), 0x2000, 0x200)
                libraries.append(LoadedModule(name, dll, image))
            path = root / "notify.exe"
            imports = (DISABLE_THREAD_LIBRARY_CALLS_SCOPED, WIN32_SYMBOLS[2], WIN32_SYMBOLS[3])
            path.write_bytes(make_disable_thread_calls_fixture(imports))
            image, mapped = map_image(path)
            check_code_targets(image, image.entry)
            exports = win32_bindings(self.library.riko_win32_export, thread_lifecycle=True)
            bindings = resolve_imports(image.imports, exports)
            handles = [module.base for module in libraries]

            def prepare(base):
                patch_image(mapped, image, base, bindings)
                struct.pack_into("<QQQ", mapped, 0x2200, *handles, 0)

            base = stack.enter_context(load_fixture(image, mapped, prepare))
            errors, failures = [], []
            names = b"plain.dll\0tls.dll\0"

            def notify(module, reason, terminating):
                return self.library.riko_notify_module_fixture(ctypes.byref(initializers[module.base]), reason, terminating)

            modules = ModuleCalls(LoadedModule("notify.exe", base, image), (), ((0x8000, names),),
                                  errors.append, dynamic=libraries, notify=notify, thread_events=True)

            @FILE_HOST
            def dispatch(operation, parameters, count, error_out):
                try:
                    errors.clear()
                    result = modules.invoke(operation, parameters[:count])
                    if errors:
                        error_out[0] = errors[-1]
                    return result
                except Exception as error:
                    failures.append(error)
                    return 0

            modules.invoke(BEGIN_DYNAMIC, ())
            self.assertEqual(modules.load_library(0x8000, wide=False), handles[0])
            self.assertEqual(modules.load_library(0x800a, wide=False), handles[1])
            no_callbacks = (ctypes.c_size_t * 0)()
            self.assertEqual(self.library.riko_start_mapped_fixture(
                base, image.entry, no_callbacks, 0, dispatch, 0x2000, 0xa00,
            ), 0)
            if failures:
                raise failures[0]
            self.assertEqual(struct.unpack("<6I", ctypes.string_at(base + 0x2340, 24)), (1, 0, 0, 87, 0, 126))

            def worker():
                with modules.guest_thread():
                    return threading.get_native_id()

            with ThreadPoolExecutor(max_workers=1) as workers:
                self.assertNotEqual(workers.submit(worker).result(timeout=5), threading.get_native_id())
            modules.invoke(END_DYNAMIC, ())
            counts = [struct.unpack("<4I", ctypes.string_at(handle + 0x2010, 16)) for handle in handles]
            self.assertEqual(counts, [(1, 1, 0, 0), (1, 1, 1, 1)])

    def test_mapped_language_handler_receives_search_and_unwind_context(self):
        from runtime.amd64_unwind import Caller, FrameSite, resolve_unwind_chain
        from runtime.seh_snapshot import linux_fault, pack_amd64_context, search_fault, unwind_to

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "seh.exe"
            path.write_bytes(make_language_handler_fixture())
            image, mapped = map_image(path)
            function = struct.unpack_from("<III", mapped, image.unwind_rva)
            chain = resolve_unwind_chain(function, lambda at, size: mapped[at:at + size],
                                         lambda begin, end: check_code_targets(image, begin, end - 1))
            self.assertEqual(chain.handler_flags, 3)
            check_code_targets(image, 0x1120)
            with load_fixture(image, mapped, lambda base: patch_image(mapped, image, base, ())) as base:
                frame = (ctypes.c_uint64 * 16)()
                args = HandlerInput(base, image.size, base + 0x1000, base + 0x1200,
                                    base + chain.handler_rva, base + chain.handler_data_rva,
                                    base + image.unwind_rva, base + image.entry,
                                    ctypes.addressof(frame), 0xe0000001, 0)
                # The fault began in a leaf frame. Its caller owns the handler.
                stack_base = ctypes.addressof(frame)
                stack = struct.pack("<QQ", base + image.entry, 0)
                leaf = base + 0x1100
                initial = Caller(leaf, stack_base, {3: 0xabc})
                initial_record = ctypes.create_string_buffer(1248)
                frame_record = ctypes.create_string_buffer(1248)
                args.exception_context = (ctypes.addressof(initial_record) + 15) & ~15
                args.frame_context = (ctypes.addressof(frame_record) + 15) & ~15
                controls = dict(eflags=0x203, cs=0x33, ss=0x2b)
                ctypes.memmove(args.exception_context, pack_amd64_context(initial, **controls), 1232)
                fault = linux_fault(11, 1, leaf, address=0x1000, trap=14, page_error=2)
                call = self.library.riko_call_language_handler_fixture

                def locate(pc):
                    if pc not in (leaf, base + image.entry):
                        return None
                    return FrameSite(base, None if pc == leaf else function,
                                     lambda at, size: mapped[at:at + size],
                                     lambda a, b: check_code_targets(image, a, b - 1))

                invoked = []

                def invoke(guest_frame, record, target_pc=0):
                    invoked.append(guest_frame)
                    args.frame = guest_frame.establisher
                    args.code, args.flags = record.code, record.flags
                    args.target_pc = target_pc
                    args.argument_count = len(record.arguments)
                    args.arguments[:len(record.arguments)] = record.arguments
                    ctypes.memmove(args.frame_context, pack_amd64_context(guest_frame.context, **controls), 1232)
                    disposition = call(ctypes.byref(args))
                    state = ctypes.string_at(base + 0x2340, 44)
                    self.assertEqual(struct.unpack("<I4xQQIIQI", state), (
                        record.flags, stack_base + 8, base + image.entry if record.flags & 2 else leaf,
                        0x52494b4f, 2, 1, 0xc0000005,
                    ))
                    self.assertEqual(struct.unpack("<3QI", ctypes.string_at(base + 0x2370, 28)),
                                     (leaf, base + image.entry, 0xabc, 0x203))
                    self.assertEqual(ctypes.c_size_t.from_address(base + 0x2390).value, target_pc)
                    return disposition

                self.assertIsNone(search_fault(fault, initial, locate, invoke, stack_base=stack_base, stack=stack))
                self.assertEqual(len(invoked), 1)
                owned = tuple(invoked)
                unwind_to(fault, owned, None, invoke)
                unwind_to(fault, owned, 0, invoke, target_pc=base + image.entry)
                self.assertEqual(len(invoked), 3)
                args.target_pc = base + 0x2340
                self.assertEqual(call(ctypes.byref(args)), 0x80070057)
                args.target_pc = 0
                args.handler = base + 0x1120
                for flags, result in ((0, 0), (1, 0xc0000025), (2, 0xc0000026)):
                    args.flags = flags
                    self.assertEqual(call(ctypes.byref(args)), result)
                args.handler = base + 0x2340
                self.assertEqual(call(ctypes.byref(args)), E_INVALIDARG)

    def test_mapped_virtual_unwind_uses_owned_stack_and_returns_a_language_handler(self):
        from runtime.amd64_unwind import FrameSite
        from runtime.seh_snapshot import CONTEXT_POINTER_BYTES, virtual_unwind_snapshot

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "virtual-unwind.exe"
            path.write_bytes(make_virtual_unwind_fixture(UNWIND_VIRTUAL, context_slots=True))
            image, mapped = map_image(path)
            self.assertNotIn(UNWIND_VIRTUAL, win32_bindings(self.library.riko_win32_export, unwind=True))
            exports = win32_bindings(self.library.riko_win32_export, unwind_snapshot=True)
            bindings = resolve_imports(image.imports, exports)
            check_code_targets(image, image.entry)
            failures = []

            @FILE_HOST
            def dispatch(operation, parameters, count, error_out):
                try:
                    self.assertEqual((operation, count), (173, 8))
                    mode, module, pc, function, context, data, frame, pointers = parameters[:count]
                    self.assertEqual((module, pc, function, context, data, frame, pointers), (
                        base, base + 0x114b, base + 0x3000, base + 0x2500, base + 0x2300, base + 0x2308, base + 0x2a00,
                    ))
                    site = FrameSite(base, struct.unpack_from("<III", mapped, 0x3000),
                                     lambda rva, amount: mapped[rva:rva + amount],
                                     lambda start, end: check_code_targets(image, start, end - 1))
                    raw = ctypes.string_at(context, 1232)
                    if struct.unpack_from("<Q", raw, 248)[0] != pc:
                        raise ValueError("Win64 context RIP disagrees with the control PC")
                    stack = ctypes.string_at(base + 0x2200, 48)
                    slots = bytearray(ctypes.string_at(pointers, CONTEXT_POINTER_BYTES))
                    result, handler, handler_data, establisher = virtual_unwind_snapshot(
                        raw, site, handler_type=mode, stack_base=base + 0x2200, stack=stack,
                        context_pointers=slots,
                    )
                    ctypes.memmove(context, bytes(result), len(result))
                    ctypes.c_uint64.from_address(data).value = handler_data
                    ctypes.c_uint64.from_address(frame).value = establisher
                    ctypes.memmove(pointers, bytes(slots), len(slots))
                    return handler
                except ValueError:
                    error_out[0] = 87
                    return 0
                except Exception as exc:
                    failures.append(exc)
                    return 0

            with load_fixture(image, mapped, lambda base: patch_image(mapped, image, base, bindings)) as base:
                slot_address = base + 0x2a00
                sentinel = b"\x54" * CONTEXT_POINTER_BYTES
                ctypes.memmove(slot_address, sentinel, len(sentinel))
                ctypes.c_uint64.from_address(base + 0x2320).value = slot_address
                xmm6 = bytes(range(16))
                ctypes.memmove(base + 0x2210, xmm6, len(xmm6))
                rbx = 0x123456798abcdef0
                ctypes.c_uint64.from_address(base + 0x2220).value = rbx
                ctypes.c_uint64.from_address(base + 0x2228).value = base + 0x1180
                context = (ctypes.c_uint8 * 1232).from_address(base + 0x2500)
                struct.pack_into("<I", context, 48, 0x10000b)
                struct.pack_into("<Q", context, 152, base + 0x2200)
                struct.pack_into("<Q", context, 248, base + 0x114b)
                oracle = None
                if sys.platform == "win32":
                    api = ctypes.WinDLL("ntdll").RtlVirtualUnwind
                    api.argtypes = [ctypes.c_uint32, *([ctypes.c_void_p] * 4),
                                    ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_uint64), ctypes.c_void_p]
                    api.restype = ctypes.c_void_p
                    saved_memory = ctypes.create_string_buffer(1248)
                    aligned = (ctypes.addressof(saved_memory) + 15) & ~15
                    ctypes.memmove(aligned, bytes(context), len(context))
                    data, frame = ctypes.c_void_p(), ctypes.c_uint64()
                    native_slots = (ctypes.c_uint64 * 32).from_buffer_copy(sentinel)
                    handler = api(1, base, base + 0x114b, base + 0x3000, aligned,
                                  ctypes.byref(data), ctypes.byref(frame), native_slots)
                    oracle = (data.value, frame.value, handler,
                              ctypes.c_uint64.from_address(aligned + 152).value,
                              ctypes.c_uint64.from_address(aligned + 248).value)
                launch = (dispatch, base, image.entry, image.size, image.unwind_rva, image.unwind_entries,
                          0x2000, 0xc00)
                self.assertEqual(self.library.riko_start_unwind_fixture(*launch), S_OK)
                if failures:
                    raise failures[0]
                self.assertEqual(struct.unpack_from("<Q", context, 152)[0], base + 0x2230)
                self.assertEqual(struct.unpack_from("<Q", context, 248)[0], base + 0x1180)
                self.assertEqual(struct.unpack_from("<Q", context, 120 + 3 * 8)[0], rbx)
                self.assertEqual(bytes(context[416 + 6 * 16:432 + 6 * 16]), xmm6)
                slots = bytearray(sentinel)
                struct.pack_into("<Q", slots, 6 * 8, base + 0x2210)
                struct.pack_into("<Q", slots, (16 + 3) * 8, base + 0x2220)
                self.assertEqual(ctypes.string_at(slot_address, len(slots)), slots)
                record = struct.unpack("<QQQI", ctypes.string_at(base + 0x2300, 28))
                self.assertEqual(record, (base + 0x3020, base + 0x2200, base + 0x1180, 7777))
                if oracle:
                    self.assertEqual(oracle, (*record[:3], base + 0x2230, base + 0x1180))
                    self.assertEqual(bytes(native_slots), slots)

                # A context with a forged RSP must leave the guest's output unchanged.
                struct.pack_into("<Q", context, 152, base + 0x2198)
                struct.pack_into("<Q", context, 248, base + 0x114b)
                before = bytes(context)
                self.assertEqual(self.library.riko_start_unwind_fixture(*launch), S_OK)
                if failures:
                    raise failures[0]
                self.assertEqual(bytes(context), before)
                self.assertEqual(ctypes.string_at(slot_address, len(slots)), slots)
                self.assertEqual(struct.unpack("<QQQI", ctypes.string_at(base + 0x2300, 28)),
                                 (*record[:2], 0, 87))

                # Aliasing the CONTEXT must fail upstream of the host decoder.
                ctypes.c_uint64.from_address(base + 0x2320).value = base + 0x2500
                self.assertEqual(self.library.riko_start_unwind_fixture(*launch), S_OK)
                self.assertFalse(failures)
                self.assertEqual(bytes(context), before)
                self.assertEqual(ctypes.c_uint32.from_address(base + 0x2318).value, 87)

                ctypes.c_uint64.from_address(base + 0x2320).value = base + 0x3000
                self.assertEqual(self.library.riko_start_unwind_fixture(*launch), S_OK)
                self.assertFalse(failures)
                self.assertEqual(bytes(context), before)
                self.assertEqual(ctypes.c_uint32.from_address(base + 0x2318).value, 998)

    def test_mapped_virtual_unwind_reads_a_live_guest_frame(self):
        from runtime.amd64_unwind import FrameSite
        from runtime.seh_snapshot import CONTEXT_POINTER_BYTES, virtual_unwind_snapshot

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "live-frame.exe"
            path.write_bytes(make_virtual_unwind_fixture(UNWIND_VIRTUAL, UNWIND_CAPTURE, context_slots=True))
            image, mapped = map_image(path)
            check_code_targets(image, image.entry, 0x1140, 0x1300)
            exports = win32_bindings(self.library.riko_win32_export, unwind=True, unwind_snapshot=True)
            bindings = resolve_imports(image.imports, exports)
            snapshot = ctypes.create_string_buffer(0x70)
            observations, failures = [], []
            copy_stack = self.library.riko_copy_unwind_stack_fixture

            @FILE_HOST
            def dispatch(operation, parameters, count, error_out):
                try:
                    mode, base, pc, function, context, data, frame, pointers = parameters[:count]
                    self.assertEqual((operation, count, base), (173, 8, guest_base))
                    self.assertEqual(function, base + 0x3000)
                    raw = ctypes.string_at(context, 1232)
                    rsp, = struct.unpack_from("<Q", raw, 152)
                    self.assertEqual(pc, struct.unpack_from("<Q", raw, 248)[0])
                    self.assertEqual(copy_stack(base + 0x2200, snapshot, len(snapshot)), E_INVALIDARG)
                    self.assertEqual(copy_stack(rsp, snapshot, len(snapshot)), S_OK)
                    site = FrameSite(base, struct.unpack_from("<III", mapped, 0x3000),
                                     lambda rva, size: mapped[rva:rva + size],
                                     lambda a, b: check_code_targets(image, a, b - 1))
                    self.assertEqual(pointers, base + 0x2a00)
                    slots = bytearray(ctypes.string_at(pointers, CONTEXT_POINTER_BYTES))
                    result, handler, handler_data, establisher = virtual_unwind_snapshot(
                        raw, site, handler_type=mode, stack_base=rsp, stack=bytes(snapshot),
                        context_pointers=slots,
                    )
                    self.assertEqual(establisher, rsp)
                    self.assertEqual(struct.unpack_from("<Q", slots, 6 * 8)[0], rsp + 0x40)
                    self.assertEqual(struct.unpack_from("<Q", slots, (16 + 3) * 8)[0], rsp + 0x60)
                    self.assertEqual(result[416 + 6 * 16:432 + 6 * 16], snapshot[0x40:0x50])
                    self.assertEqual(result[120 + 3 * 8:128 + 3 * 8], snapshot[0x60:0x68])
                    observations.append((rsp, handler))
                    ctypes.memmove(context, bytes(result), len(result))
                    ctypes.c_uint64.from_address(data).value = handler_data
                    ctypes.c_uint64.from_address(frame).value = establisher
                    ctypes.memmove(pointers, bytes(slots), len(slots))
                    return handler
                except Exception as exc:
                    failures.append(exc)
                    error_out[0] = 87
                    return 0

            with load_fixture(image, mapped, lambda base: patch_image(mapped, image, base, bindings)) as guest_base:
                ctypes.c_uint64.from_address(guest_base + 0x2320).value = guest_base + 0x2a00
                self.assertEqual(copy_stack(guest_base + 0x2200, snapshot, len(snapshot)), E_INVALIDARG)
                self.assertEqual(self.library.riko_start_unwind_fixture(
                    dispatch, guest_base, image.entry, image.size, image.unwind_rva, image.unwind_entries, 0x2000, 0xc00,
                ), S_OK)
                if failures:
                    raise failures[0]
                self.assertEqual(len(observations), 1)
                rsp, handler = observations[0]
                self.assertEqual(handler, guest_base + 0x1300)
                unwound = ctypes.string_at(guest_base + 0x2500, 1232)
                self.assertEqual(struct.unpack_from("<Q", unwound, 152)[0], rsp + len(snapshot))
                self.assertEqual(struct.unpack_from("<Q", unwound, 248)[0], guest_base + 0x1049)
                self.assertEqual(copy_stack(rsp, snapshot, len(snapshot)), E_INVALIDARG)

    def test_native_unwind_lookup_finds_only_owned_function_ranges(self):
        for unsorted in (False, True):
            with self.subTest(unsorted=unsorted), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "function-table.exe"
                path.write_bytes(make_unwind_fixture((UNWIND_LOOKUP,), unsorted=unsorted))
                image, mapped = map_image(path)
                exports = win32_bindings(self.library.riko_win32_export, unwind=True)
                bindings = resolve_imports(image.imports, exports)
                check_code_targets(image, image.entry)
                with load_fixture(image, mapped, lambda base: patch_image(mapped, image, base, bindings)) as base:
                    rc = self.library.riko_start_unwind_fixture(
                        FILE_HOST(), base, image.entry, image.size, image.unwind_rva, image.unwind_entries, 0x2000, 0x800,
                    )
                    data = struct.unpack("<7Q", ctypes.string_at(base + 0x2340, 56))
                    if unsorted:
                        self.assertEqual((rc, data), (E_INVALIDARG, (0,) * 7))
                    else:
                        self.assertEqual(rc, S_OK)
                        self.assertEqual(data, (base, base + 0x3000, base, base + 0x300c, 0, 0, 0))

    def test_mapped_exe_calls_an_adjacent_mapped_dll_export(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            library = root / "fixture.dll"
            executable = root / "main.exe"
            library.write_bytes(make_export_library())
            executable.write_bytes(make_fixture())
            module, dll_bytes = map_library(library)
            image, exe_bytes = map_image(executable)
            function = module.exports["Hash"]
            check_code_targets(module, function.rva)
            check_code_targets(image, image.entry, *image.tls.callbacks)
            callbacks = (ctypes.c_size_t * len(image.tls.callbacks))(*image.tls.callbacks)
            with load_fixture(module, dll_bytes, lambda base: patch_image(dll_bytes, module, base, ())) as dll_base:
                exports = win32_bindings(self.library.riko_win32_export)
                exports["fixture.dll", "Hash"] = dll_base + function.rva
                bindings = resolve_imports(image.imports, exports)
                with load_fixture(image, exe_bytes, lambda base: patch_image(exe_bytes, image, base, bindings)) as exe_base:
                    self.assertNotEqual(dll_base, exe_base)
                    rc = self.library.riko_start_mapped_fixture(
                        exe_base, image.entry, callbacks, len(callbacks), FILE_HOST(), 0x2000, 0x200,
                    )
                    self.assertEqual(rc, 0x4711)
                    self.assertEqual(ctypes.c_uint32.from_address(exe_base + 0x2000).value, 45)

    def test_mapped_dll_exports_are_callable_by_module_handle_and_ordinal(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            library, executable = root / "fixture.dll", root / "main.exe"
            library.write_bytes(make_export_library())
            imports = (MODULE_SYMBOLS[0], ("KERNEL32.dll", "GetModuleHandleW"), ("KERNEL32.dll", "GetProcAddress"))
            executable.write_bytes(make_module_lookup_fixture(imports))
            module, dll_bytes = map_library(library)
            image, exe_bytes = map_image(executable)
            check_code_targets(module, module.exports["Hash"].rva)
            check_code_targets(image, image.entry)
            exports = win32_bindings(self.library.riko_win32_export, modules=True)
            bindings = resolve_imports(image.imports, exports)
            callbacks = (ctypes.c_size_t * 0)()
            with load_fixture(module, dll_bytes, lambda base: patch_image(dll_bytes, module, base, ())) as dll_base:
                with load_fixture(image, exe_bytes, lambda base: patch_image(exe_bytes, image, base, bindings)) as exe_base:
                    readonly = (ctypes.c_ubyte * 0x200).from_address(exe_base + 0x3000)
                    guest_errors, errors = [], []
                    backend = ModuleCalls(LoadedModule("main.exe", exe_base, image),
                                          (LoadedModule("fixture.dll", dll_base, module),),
                                          ((exe_base + 0x3000, readonly),), guest_errors.append)

                    @FILE_HOST
                    def dispatch(operation, params, count, error_out):
                        try:
                            guest_errors.clear()
                            args = params[:count]
                            if operation == 40:
                                result = backend.proc_address(*args)
                            else:
                                result = backend.module_handle(*args, wide=operation == 39)
                            if guest_errors:
                                error_out[0] = guest_errors[-1]
                            return result
                        except Exception as exc:
                            errors.append(exc)
                            return 0

                    rc = self.library.riko_start_mapped_fixture(
                        exe_base, image.entry, callbacks, 0, dispatch, 0x2000, 0x800,
                    )
                    if errors:
                        raise errors[0]
                    self.assertEqual(rc, 0x4711)
                    target = dll_base + 0x1060
                    values = struct.unpack("<5Q", ctypes.string_at(exe_base + 0x2340, 40))
                    self.assertEqual(values, (exe_base, dll_base, target, target, 0))
                    self.assertEqual(guest_errors, [127])

    def test_mapped_run_time_loading_tracks_references_and_rolls_back_failed_attach(self):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as stack:
            root = Path(directory)
            modules, initializers, callback_arrays = [], {}, []
            for name, fail in (("fixture.dll", False), ("failed.dll", True)):
                path = root / name
                path.write_bytes(make_initialized_library(fail=fail, dynamic=True))
                image, mapped = map_library(path)
                check_code_targets(image, image.entry, *image.tls.callbacks, image.exports["Hash"].rva)
                base = stack.enter_context(load_fixture(image, mapped,
                                           lambda address: patch_image(mapped, image, address, ())))
                callbacks = (ctypes.c_size_t * len(image.tls.callbacks))(*image.tls.callbacks)
                callback_arrays.append(callbacks)
                initializers[base] = ModuleInitializer(base, image.entry, callbacks, len(callbacks), 0x2000, 0x200)
                modules.append(LoadedModule(name, base, image))
            path = root / "dynamic.exe"
            path.write_bytes(make_dynamic_library_fixture((*DYNAMIC_MODULE_SYMBOLS, *MODULE_SYMBOLS[1:])))
            image, mapped = map_image(path)
            check_code_targets(image, image.entry)
            bindings = resolve_imports(image.imports, win32_bindings(self.library.riko_win32_export, modules=True))
            base = stack.enter_context(load_fixture(image, mapped,
                                       lambda address: patch_image(mapped, image, address, bindings)))
            readonly = (ctypes.c_ubyte * 0x200).from_address(base + 0x3000)
            notifications, errors, failures = [], [], []

            def notify(module, reason, terminating):
                notifications.append((module.name, reason, terminating))
                self.assertEqual(backend.free_library(module.base), 0)  # Reject recursive mutation from DllMain.
                self.assertEqual(errors.pop(), 50)
                return self.library.riko_notify_module_fixture(
                    ctypes.byref(initializers[module.base]), reason, terminating,
                )

            backend = ModuleCalls(LoadedModule("dynamic.exe", base, image), (),
                                  ((base + 0x3000, readonly),), errors.append, dynamic=modules, notify=notify)

            @FILE_HOST
            def dispatch(operation, params, count, error_out):
                try:
                    previous = len(errors)
                    result = backend.invoke(operation, params[:count])
                    if len(errors) > previous:
                        error_out[0] = errors[-1]
                    return result
                except Exception as error:
                    failures.append(error)
                    return 0

            rc = self.library.riko_start_dynamic_chain_fixture(
                base, image.entry, (ctypes.c_size_t * 0)(), 0, dispatch, 0x2000, 0x800,
                (ModuleInitializer * 0)(), 0,
            )
            if failures:
                raise failures[0]
            self.assertEqual(rc, 0)
            good, failed = (module.base for module in modules)
            self.assertEqual(struct.unpack("<11Q", ctypes.string_at(base + 0x2340, 88)),
                             (0, good, good, 1, good + 0x1060, 1, 0, 0, 0, good, 0))
            self.assertEqual(errors, [126, 126, 6, 1114, 50])
            self.assertEqual(notifications, [
                ("fixture.dll", 1, False), ("fixture.dll", 0, False),
                ("failed.dll", 1, False), ("failed.dll", 0, False),
                ("fixture.dll", 1, False), ("fixture.dll", 0, True),
            ])
            self.assertEqual(struct.unpack("<II", ctypes.string_at(good + 0x2018, 8)), (2, 2))
            self.assertEqual(struct.unpack("<II", ctypes.string_at(failed + 0x2018, 8)), (1, 1))
            self.assertEqual(ctypes.c_ubyte.from_address(good + 0x2024).value, 1)
            self.assertEqual(ctypes.c_ubyte.from_address(failed + 0x2024).value, 0)
            self.assertFalse(backend.references)

    def test_mapped_module_filenames_return_guest_paths_and_bound_outputs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            library, executable = root / "fixture.dll", root / "filenames.exe"
            library.write_bytes(make_export_library())
            imports = (MODULE_SYMBOLS[1], MODULE_FILENAMES[0],
                       ("kernel32.dll", "GetModuleFileNameW"), WIN32_SYMBOLS[2])
            executable.write_bytes(make_module_filename_fixture(imports))
            module, dll_bytes = map_library(library)
            image, exe_bytes = map_image(executable)
            check_code_targets(image, image.entry)
            bindings = resolve_imports(image.imports, win32_bindings(self.library.riko_win32_export, modules=True))
            main_path, dll_path = r"D:\Guest\filenames.exe", "D:\\Guest\\caf\u00e9.dll"
            with load_fixture(module, dll_bytes, lambda base: patch_image(dll_bytes, module, base, ())) as dll_base:
                with load_fixture(image, exe_bytes, lambda base: patch_image(exe_bytes, image, base, bindings)) as base:
                    readonly = (ctypes.c_ubyte * 0x200).from_address(base + 0x3000)
                    writable = (ctypes.c_ubyte * 0x800).from_address(base + 0x2000)
                    errors, last = [], []
                    backend = ModuleCalls(
                        LoadedModule("filenames.exe", base, image, main_path),
                        (LoadedModule("fixture.dll", dll_base, module, dll_path),),
                        ((base + 0x3000, readonly),), last.append, writable=((base + 0x2000, writable),),
                    )

                    @FILE_HOST
                    def dispatch(operation, params, count, error_out):
                        try:
                            last.clear()
                            args = params[:count]
                            if operation == 39:
                                value = backend.module_handle(*args, wide=True)
                            else:
                                self.assertIn(operation, (213, 214))
                                value = backend.module_filename(*args, wide=operation == 214)
                            if last:
                                error_out[0] = last[-1]
                            return value
                        except Exception as error:
                            errors.append(error)
                            return 0

                    ctypes.memset(base + 0x2200, 0xa5, 0xb0)
                    result = self.library.riko_start_mapped_fixture(
                        base, image.entry, (ctypes.c_size_t * 0)(), 0, dispatch, 0x2000, 0x800,
                    )
                    if errors:
                        raise errors[0]
                    self.assertEqual(result, 0)
                    self.assertEqual(struct.unpack("<12I", ctypes.string_at(base + 0x2340, 48)),
                                     (len(main_path), 0, len(dll_path), 0, 4, 122, 0, 126, 0, 998, 0, 122))
                    self.assertEqual(ctypes.string_at(base + 0x2200, 32),
                                     (main_path.encode("ascii") + b"\0").ljust(32, b"\xa5"))
                    self.assertEqual(ctypes.string_at(base + 0x2240, 64),
                                     (dll_path + "\0").encode("utf-16-le").ljust(64, b"\xa5"))
                    self.assertEqual(ctypes.string_at(base + 0x2280, 8), (dll_path[:3] + "\0").encode("utf-16-le"))
                    self.assertEqual(ctypes.string_at(base + 0x2290, 8), b"\xa5" * 8)
                    self.assertEqual(ctypes.string_at(base + 0x22a0, 8), b"\xa5" * 8)
        if sys.platform == "win32":
            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            for suffix, unit in (("A", 1), ("W", 2)):
                filename = getattr(kernel, "GetModuleFileName" + suffix)
                filename.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32]
                full = ctypes.create_string_buffer(32768 * unit)
                self.assertGreater(filename(None, full, 32768), 4)
                self.assertEqual(ctypes.get_last_error(), 0)
                tiny = ctypes.create_string_buffer(4 * unit)
                self.assertEqual(filename(None, tiny, 4), 4)
                self.assertEqual(ctypes.get_last_error(), 122)
                self.assertEqual(tiny.raw, full.raw[:3 * unit] + bytes(unit))
                self.assertEqual(filename(1, tiny, 4), 0)
                self.assertEqual(ctypes.get_last_error(), 126)

    def test_native_math_uses_xmm_arguments_and_returns(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "math-test.exe"
            values = ((-1.5, 0), (2.75, 0), (-1.5, 0), (2.25, 0),
                      (-0.25, 0), (3.9, 0), (-2.5, 0), (2.5, 0),
                      (-0.0, 0), (-3.25, 0), (3.0, -0.0), (-3.0, 0.0),
                      (-9.0, 0), (9.0, 0))
            operands = tuple((value, sign, bool(index % 2)) for index, (value, sign) in enumerate(values))
            imports = CRT_MATH_SYMBOLS + (CRT_SYMBOLS[2],)
            path.write_bytes(make_math_fixture(imports, operands))
            image, mapped = map_image(path)
            check_code_targets(image, image.entry)
            exports = win32_bindings(self.library.riko_win32_export, crt=True)
            bindings = resolve_imports(image.imports, exports)
            empty = (ctypes.c_size_t * 0)()
            with load_fixture(image, mapped, lambda base: patch_image(mapped, image, base, bindings)) as base:
                rc = self.library.riko_start_mapped_fixture(base, image.entry, empty, 0, FILE_HOST(), 0x2000, 0x800)
                self.assertEqual(rc, 33)
                actual = tuple(struct.unpack("f" if single else "d", ctypes.string_at(base + 0x2340 + index * 8,
                                                                                     4 if single else 8))[0]
                               for index, (_, _, single) in enumerate(operands))
                self.assertEqual(actual[:12], (-2., 2., -1., 3., -0., 3., -3., 3., 0., 3.25, -3., 3.))
                self.assertEqual(math.copysign(1, actual[4]), -1.)
                self.assertEqual(math.copysign(1, actual[8]), 1.)
                self.assertTrue(math.isnan(actual[12]))
                self.assertEqual(actual[13], 3.)

    def test_trig_and_cube_root_bind_through_pe_iat(self):
        for invalid in (False, True):
            with self.subTest(invalid=invalid), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "trig.exe"
                err = CRT_SYMBOLS[2]
                imports = (*CRT_TRIG_SYMBOLS, err)
                operands = [
                    (0., 0., False), (-1., 0., True), (-1., 0., False), (1., 0., True),
                    (math.inf, 0., False), (1., 0., True), (-8., 0., True),
                    (0., 0., False), (math.pi / 2, 0., True), (-0., 0., False),
                    (math.pi / 2, 0., True), (0., 0., False), (0., 0., True),
                    (-0., -1., False), (1., -1., True),
                ]
                if invalid:
                    operands[0] = (2., 0., False)
                    operands[7] = (math.inf, 0., False)
                path.write_bytes(make_math_fixture(imports, operands))
                image, mapped = map_image(path)
                check_code_targets(image, image.entry)
                exports = win32_bindings(self.library.riko_win32_export, crt=True)
                bindings = resolve_imports(image.imports, exports)
                callbacks = (ctypes.c_size_t * 0)()
                with load_fixture(image, mapped, lambda address: patch_image(mapped, image, address, bindings)) as base:
                    rc = self.library.riko_start_mapped_fixture(
                        base, image.entry, callbacks, 0, FILE_HOST(), 0x2000, 0xa00,
                    )
                    self.assertEqual(rc, 33 if invalid else 0)
                    expected = [math.pi / 2, math.pi, -math.pi / 2, math.pi / 2, math.pi / 2,
                                math.pi / 4, -2., 1., 0., -0., 1., 0., 0., -math.pi, 3 * math.pi / 4]
                    for index, (want, (_, _, single)) in enumerate(zip(expected, operands)):
                        fmt = "<f" if single else "<d"
                        got, = struct.unpack(fmt, ctypes.string_at(base + 0x2340 + 8 * index, struct.calcsize(fmt)))
                        if invalid and index in (0, 7):
                            self.assertTrue(math.isnan(got))
                        else:
                            self.assertAlmostEqual(got, want, places=6 if single else 14)
                        if index == 9:
                            self.assertEqual(math.copysign(1., got), -1.)

    def test_log_remainder_and_erf_bind_through_pe_iat(self):
        for mode, expected_errno in (("normal", 0), ("pole", 34), ("domain", 33)):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "math-domain.exe"
                operands = [
                    (math.e, 0., False), (1., 0., True), (32., 0., False), (.5, 0., True),
                    (100., 0., True), (-7., 4., False), (7., 4., True), (7., 4., True), (1., 0., True),
                ]
                expected = [1., 0., 5., -1., 2., -3., 3., -1., math.erf(1.)]
                if mode == "pole":
                    operands[0] = (-0., 0., False)
                    expected[0] = -math.inf
                elif mode == "domain":
                    operands[0] = (-1., 0., False)
                    operands[5] = (7., 0., False)
                    expected[0] = expected[5] = math.nan
                imports = (*CRT_LOG_REMAINDER_SYMBOLS, CRT_SYMBOLS[2])
                path.write_bytes(make_math_fixture(imports, operands))
                image, mapped = map_image(path)
                check_code_targets(image, image.entry)
                exports = win32_bindings(self.library.riko_win32_export, crt=True)
                bindings = resolve_imports(image.imports, exports)
                callbacks = (ctypes.c_size_t * 0)()
                with load_fixture(image, mapped, lambda address: patch_image(mapped, image, address, bindings)) as base:
                    rc = self.library.riko_start_mapped_fixture(
                        base, image.entry, callbacks, 0, FILE_HOST(), 0x2000, 0xa00,
                    )
                    self.assertEqual(rc, expected_errno)
                    for index, (want, (_, _, single)) in enumerate(zip(expected, operands)):
                        fmt = "<f" if single else "<d"
                        got, = struct.unpack(fmt, ctypes.string_at(base + 0x2340 + 8 * index, struct.calcsize(fmt)))
                        if math.isnan(want):
                            self.assertTrue(math.isnan(got))
                        else:
                            self.assertAlmostEqual(got, want, places=6 if single else 14)

    def test_library_attach_precedes_exe_and_dependency_failure_stops_entry(self):
        for failure in (False, True):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as directory, ExitStack() as stack:
                root = Path(directory)
                exports = win32_bindings(self.library.riko_win32_export)
                initializers, bases, tls_arrays = [], [], []
                for index in range(2):
                    path = root / f"dependency-{index}.dll"
                    path.write_bytes(make_initialized_library(depends=index == 1, fail=index == 1 and failure))
                    image, mapped = map_library(path)
                    check_code_targets(image, image.entry, *image.tls.callbacks, image.exports["Hash"].rva)
                    bindings = resolve_imports(image.imports, exports)
                    base = stack.enter_context(load_fixture(
                        image, mapped, lambda address: patch_image(mapped, image, address, bindings),
                    ))
                    bases.append(base)
                    tls_arrays.append((ctypes.c_size_t * len(image.tls.callbacks))(*image.tls.callbacks))
                    initializers.append(ModuleInitializer(base, image.entry, tls_arrays[-1], len(tls_arrays[-1]),
                                                          0x2000, 0x200))
                    exports["fixture.dll", "Hash"] = base + image.exports["Hash"].rva

                path = root / "main.exe"
                path.write_bytes(make_fixture())
                image, mapped = map_image(path)
                check_code_targets(image, image.entry, *image.tls.callbacks)
                bindings = resolve_imports(image.imports, exports)
                callbacks = (ctypes.c_size_t * len(image.tls.callbacks))(*image.tls.callbacks)
                library_table = (ModuleInitializer * len(initializers))(*initializers)
                with load_fixture(image, mapped, lambda base: patch_image(mapped, image, base, bindings)) as base:
                    rc = self.library.riko_start_chain_fixture(
                        base, image.entry, callbacks, len(callbacks), FILE_HOST(), 0x2000, 0x200,
                        library_table, len(library_table),
                    )
                    self.assertEqual(rc, 0x8007045A if failure else 0x4711)
                    self.assertEqual(ctypes.c_uint32.from_address(base + 0x2000).value, 0 if failure else 45)
                    for dll_base in bases:
                        self.assertEqual(struct.unpack("<II", ctypes.string_at(dll_base + 0x2010, 8)),
                                         (0x4711, 1))

    def test_crt_startup_uses_explicit_command_line_argv_and_environment(self):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as stack:
            path = Path(directory) / "process-test.exe"
            path.write_bytes(make_process_fixture((*PROCESS_SYMBOLS, WINMAIN_COMMAND_LINE)))
            image, mapped = map_image(path)
            exports = win32_bindings(self.library.riko_win32_export, crt=True)
            bindings = resolve_imports(image.imports, exports)
            dll_path = path.with_suffix(".dll")
            dll_path.write_bytes(make_process_library(PROCESS_SYMBOLS[1:3]))
            dll, dll_bytes = map_library(dll_path)
            check_code_targets(dll, dll.entry, *dll.tls.callbacks)
            dll_bindings = resolve_imports(dll.imports, exports)
            dll_base = stack.enter_context(load_fixture(
                dll, dll_bytes, lambda base: patch_image(dll_bytes, dll, base, dll_bindings),
            ))
            callbacks = (ctypes.c_size_t * 0)()
            dll_callbacks = (ctypes.c_size_t * len(dll.tls.callbacks))(*dll.tls.callbacks)
            modules = (ModuleInitializer * 1)(
                ModuleInitializer(dll_base, dll.entry, dll_callbacks, len(dll_callbacks), 0x2000, 0x800),
            )
            check_code_targets(image, image.entry)
            argv = b"example.exe\0--local\0"
            env = b"RIKO=one\0"
            command_line = b"example.exe --local"
            strings = [ctypes.create_string_buffer(part) for part in (argv, env, command_line)]
            params = ProcessInput(ctypes.addressof(strings[0]), len(argv), ctypes.addressof(strings[1]), len(env),
                                  ctypes.addressof(strings[2]), len(command_line))
            with load_fixture(image, mapped, lambda base: patch_image(mapped, image, base, bindings)) as base:
                launch = base, image.entry, callbacks, 0, FILE_HOST(), 0x2000, 0x800, modules, len(modules)
                rc = self.library.riko_start_process_fixture(*launch, ctypes.byref(params))
                self.assertEqual(rc, S_OK)
                self.assertEqual(ctypes.c_uint32.from_address(dll_base + 0x2000).value, 45)
                data = ctypes.string_at(base + 0x2340, 56)
                actual = struct.unpack("<8sIIQ8sI4x8sII", data)
                self.assertEqual(actual, (b"example.", 0, 2, 0, b"--local\0", 0, b"RIKO=one", 22, 22))
                offset = ctypes.c_uint64.from_address(base + 0x2378)
                self.assertEqual(offset.value, len(b"example.exe "))
                for command, tail in (
                    (b'"some path/example.exe" \t --local "a b"', b'--local "a b"'),
                    (b'"some path"/example.exe\t--local', b"--local"),
                    (b"example.exe   ", b""),
                    (b'"unterminated path', b""),
                ):
                    line = ctypes.create_string_buffer(command)
                    params.command_line, params.command_line_bytes = ctypes.addressof(line), len(command)
                    self.assertEqual(self.library.riko_start_process_fixture(*launch, ctypes.byref(params)), S_OK)
                    self.assertEqual(offset.value, len(command) - len(tail))
                    self.assertEqual(command[offset.value:], tail)
                params.argv_bytes -= 1  # Missing final NUL is rejected before guest entry.
                self.assertEqual(self.library.riko_start_process_fixture(*launch, ctypes.byref(params)), E_INVALIDARG)

    def test_native_c_locale_predicates_and_case_conversion(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ctype-test.exe"
            calls = (("isalnum", ord("9")), ("isalpha", ord("Z")), ("isdigit", -1),
                     ("islower", ord("A")), ("isupper", ord("A")), ("isspace", 11),
                     ("isspace", 28), ("isxdigit", ord("f")), ("isxdigit", ord("g")),
                     ("tolower", ord("R")), ("toupper", ord("i")), ("toupper", -1), ("isalpha", 0xe7))
            path.write_bytes(make_ctype_fixture(CRT_CTYPE_SYMBOLS, calls))
            image, mapped = map_image(path)
            check_code_targets(image, image.entry)
            bindings = resolve_imports(image.imports, win32_bindings(self.library.riko_win32_export, crt=True))
            empty = (ctypes.c_size_t * 0)()
            with load_fixture(image, mapped, lambda base: patch_image(mapped, image, base, bindings)) as base:
                rc = self.library.riko_start_mapped_fixture(base, image.entry, empty, 0, FILE_HOST(), 0x2000, 0x800)
                self.assertEqual(rc, S_OK)
                data = ctypes.string_at(base + 0x2340, len(calls) * 4)
                self.assertEqual(struct.unpack("<13i", data), (1, 1, 0, 0, 1, 1, 0, 1, 0, 114, 73, -1, 0))

    def test_native_critical_sections_are_recursive_and_scope_owned(self):
        self.assertEqual(self.library.riko_probe_critical_section(), 1)
        aliases = {"InitializeCriticalSection", "EnterCriticalSection", "LeaveCriticalSection", "DeleteCriticalSection"}
        imports = tuple(("kernel32.dll" if symbol in aliases else dll, symbol) for dll, symbol in SYNC_SYMBOLS)
        imports += (("kernel32.dll", "GetLastError"),)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sync-test.exe"
            path.write_bytes(make_critical_section_fixture(imports))
            image, mapped = map_image(path)
            check_code_targets(image, image.entry)
            bindings = resolve_imports(image.imports, win32_bindings(self.library.riko_win32_export, sync=True))
            empty = (ctypes.c_size_t * 0)()
            with load_fixture(image, mapped, lambda base: patch_image(mapped, image, base, bindings)) as base:
                rc = self.library.riko_start_mapped_fixture(base, image.entry, empty, 0, FILE_HOST(), 0x2000, 0x800)
                self.assertEqual(rc, S_OK)
                data = ctypes.string_at(base + 0x2340, 20)
                self.assertEqual(struct.unpack("<5I", data), (1, 0, 87, 1, 1))

    def test_native_conditions_wake_and_reacquire_the_critical_section(self):
        self.assertEqual(self.library.riko_probe_condition_variable(), 1)
        imports = SYNC_SYMBOLS + CONDITION_SYMBOLS + (("kernel32.dll", "GetLastError"),)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "condition-test.exe"
            path.write_bytes(make_condition_fixture(imports))
            image, mapped = map_image(path)
            check_code_targets(image, image.entry)
            bindings = resolve_imports(image.imports, win32_bindings(self.library.riko_win32_export, sync=True))
            empty = (ctypes.c_size_t * 0)()
            with load_fixture(image, mapped, lambda base: patch_image(mapped, image, base, bindings)) as base:
                rc = self.library.riko_start_mapped_fixture(base, image.entry, empty, 0, FILE_HOST(), 0x2000, 0x800)
                self.assertEqual(rc, S_OK)
                data = ctypes.string_at(base + 0x2340, 16)
                self.assertEqual(struct.unpack("<4I", data), (0, 1460, 0, 87))

    def test_native_pe_file_calls_use_mapped_guest_buffers(self):
        self.check_native_file_calls()

    def test_mapped_crt_checked_copy_and_append_preserve_termination_and_bounds(self):
        def wide(value):
            return value.encode("utf-16-le")

        cases = (
            ("strcpy_s", 4, b"ab\0!tail", b"abc\0", 0, b"abc\0tail"),
            ("strcpy_s", 4, b"ab\0!tail", b"zzzzx\0", 34, b"\0zzztail"),
            ("strcpy_s", 0, b"ab\0!tail", b"z\0", 22, b"ab\0!tail"),
            ("strcat_s", 4, b"ab\0!tail", b"Z\0", 0, b"abZ\0tail"),
            ("strcat_s", 4, b"abcdtail", b"Z\0", 22, b"\0bcdtail"),
            ("strcat_s", 4, b"ab\0!tail", None, 22, b"\0b\0!tail"),
            ("wcscpy_s", 4, wide("abc!tail"), wide("\u03a9z\0"), 0, wide("\u03a9z\0!tail")),
            ("wcscat_s", 4, wide("a\0!!tail"), wide("\u03a9x\0"), 0, wide("a\u03a9x\0tail")),
            ("wcscat_s", 4, wide("a\0!!tail"), wide("\u03a9xy\0"), 34, wide("\0\u03a9xytail")),
            ("strncpy_s", 4, b"1234tail", b"abcz\0", 0, b"abc\0tail", 3),
            ("strncpy_s", 4, b"1234tail", b"abcz\0", 34, b"\0bcztail", 4),
            ("strncpy_s", 4, b"1234tail", b"abcz\0", 80, b"abc\0tail", -1),
            ("strncpy_s", 4, b"1234tail", b"abc\0", 0, b"abc\0tail", -1),
            ("strncpy_s", 4, b"1234tail", None, 0, b"\x00234tail", 0),
        )
        imports = (*CRT_CHECKED_STRINGS, CRT_WIDE_AND_BOUNDED[0], CRT_SYMBOLS[2])
        def guest_errno(result):
            return result if result in (22, 34) else 77

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "crt-checked.exe"
            inputs = [(n, c, s, *count) for n, c, _, s, _, _, *count in cases]
            path.write_bytes(make_checked_string_fixture(imports, inputs))
            image, mapped = map_image(path)
            check_code_targets(image, image.entry)
            bindings = resolve_imports(image.imports, win32_bindings(self.library.riko_win32_export, crt=True))
            with load_fixture(image, mapped, lambda base: patch_image(mapped, image, base, bindings)) as base:
                start = base + 0x2200
                for index, (_, _, initial, *_) in enumerate(cases):
                    ctypes.memmove(start + index * 24, initial.ljust(16, b"\xa5"), 16)
                result = self.library.riko_start_mapped_fixture(
                    base, image.entry, (ctypes.c_size_t * 0)(), 0, FILE_HOST(), 0x2000, 0x800,
                )
                self.assertEqual(result, 0)
                for index, (_, _, _, _, error, expected, *_) in enumerate(cases):
                    observed = ctypes.string_at(start + index * 24, 24)
                    self.assertEqual(observed, expected.ljust(16, b"\xa5") + struct.pack("<2i", error, guest_errno(error)))
        if sys.platform == "win32":
            crt = ctypes.CDLL("ucrtbase")
            crt._errno.restype = ctypes.POINTER(ctypes.c_int)
            errno = crt._errno()
            saved_errno = errno[0]
            handler_type = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                                           ctypes.c_uint, ctypes.c_size_t)
            calls = []
            handler = handler_type(lambda *_: calls.append(True))
            set_handler = crt._set_thread_local_invalid_parameter_handler
            set_handler.argtypes = [ctypes.c_void_p]
            set_handler.restype = ctypes.c_void_p
            previous = set_handler(handler)
            try:
                for name, capacity, initial, source, error, expected, *count in cases:
                    with self.subTest(name=name, capacity=capacity, source=source):
                        calls.clear()
                        operation = getattr(crt, name)
                        operation.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p,
                                              *([ctypes.c_size_t] if count else [])]
                        buffer = ctypes.create_string_buffer(initial.ljust(16, b"\xa5"), 16)
                        errno[0] = 77
                        self.assertEqual(operation(buffer, capacity, source, *count), error)
                        self.assertEqual(errno[0], guest_errno(error))
                        self.assertEqual(buffer.raw, expected.ljust(16, b"\xa5"))
                        self.assertEqual(len(calls), int(error in (22, 34)))
            finally:
                set_handler(previous)
                errno[0] = saved_errno

    def test_mapped_crt_wcsdup_copies_utf16_to_guest_heap(self):
        source = "A\u03a9z\0".encode("utf-16-le")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "crt-wcsdup.exe"
            path.write_bytes(make_wcsdup_fixture((CRT_WIDE_AND_BOUNDED[1], CRT_SYMBOLS[6]), source))
            image, mapped = map_image(path)
            check_code_targets(image, image.entry)
            bindings = resolve_imports(image.imports, win32_bindings(self.library.riko_win32_export, crt=True))
            with load_fixture(image, mapped, lambda base: patch_image(mapped, image, base, bindings)) as base:
                result = self.library.riko_start_mapped_fixture(
                    base, image.entry, (ctypes.c_size_t * 0)(), 0, FILE_HOST(), 0x2000, 0x800,
                )
                self.assertEqual(result, 0)
                address, copied, failed = struct.unpack("<Q8sQ", ctypes.string_at(base + 0x2340, 24))
                self.assertTrue(address)
                self.assertNotEqual(address, base + 0x3000)
                self.assertEqual(copied, source)
                self.assertEqual(failed, 0)
        if sys.platform == "win32":
            crt = ctypes.CDLL("ucrtbase")
            crt._wcsdup.argtypes = [ctypes.c_void_p]
            crt._wcsdup.restype = ctypes.c_void_p
            crt.free.argtypes = [ctypes.c_void_p]
            crt.free.restype = None
            address = crt._wcsdup(source)
            self.assertTrue(address)
            try:
                self.assertEqual(ctypes.string_at(address, len(source)), source)
                self.assertIsNone(crt._wcsdup(None))
            finally:
                crt.free(address)

    def test_mapped_pe_crt_formatting_and_independent_tokenizer_contexts(self):
        formatted = (
            (-1, 16, b"ffffffff"), (-1, 2, b"1" * 32), (-2147483648, 10, b"-2147483648"),
            (35, 36, b"z"), (0, 10, b"0"),
        )
        cases = (
            ("strtok_s", 0x2300, 0x2340, b" ,alpha,beta;tail\0", b" ,\0", b";\0",
             ((2, 8), (8, 13), (13, 17), (None, 17)), b" ,alpha\0beta\0tail\0"),
            ("wcstok_s", 0x2320, 0x2380, "|\u03a9|xy+z\0".encode("utf-16-le"),
             "|\0".encode("utf-16-le"), "+\0".encode("utf-16-le"),
             ((2, 6), (6, 12), (12, 14), (None, 14)), "|\u03a9\0xy\0z\0".encode("utf-16-le")),
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "crt-text.exe"
            path.write_bytes(make_text_conversion_fixture(CRT_TEXT_CONVERT, [entry[:2] for entry in formatted]))
            image, mapped = map_image(path)
            check_code_targets(image, image.entry)
            bindings = resolve_imports(image.imports, win32_bindings(self.library.riko_win32_export, crt=True))
            with load_fixture(image, mapped, lambda base: patch_image(mapped, image, base, bindings)) as base:
                for _, source, _, raw, *_ in cases:
                    ctypes.memmove(base + source, raw, len(raw))
                for index in range(len(formatted)):
                    ctypes.memset(base + 0x2200 + 48 * index, 0xa5, 40)
                result = self.library.riko_start_mapped_fixture(
                    base, image.entry, (ctypes.c_size_t * 0)(), 0, FILE_HOST(), 0x2000, 0x800,
                )
                self.assertEqual(result, 0)
                for index, (_, _, expected) in enumerate(formatted):
                    addr = base + 0x2200 + 48 * index
                    self.assertEqual(ctypes.c_size_t.from_address(addr + 40).value, addr)
                    self.assertEqual(ctypes.string_at(addr, 40), (expected + b"\0").ljust(40, b"\xa5"))
                for _, source, trace, raw, _, _, offsets, edited in cases:
                    trace = (ctypes.c_size_t * 8).from_address(base + trace)
                    start = base + source
                    self.assertEqual(list(trace), [
                        start + offset if offset is not None else 0 for pair in offsets for offset in pair
                    ])
                    self.assertEqual(ctypes.string_at(start, len(raw)), edited)
        if sys.platform == "win32":
            crt = ctypes.CDLL("ucrtbase")
            crt._itoa.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_int]
            crt._itoa.restype = ctypes.c_void_p
            for value, radix, expected in formatted:
                output = ctypes.create_string_buffer(33)
                self.assertEqual(crt._itoa(value, output, radix), ctypes.addressof(output))
                self.assertEqual(output.value, expected)
            for name, _, _, raw, initial, continuation, offsets, edited in cases:
                tokenize = getattr(crt, name)
                tokenize.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
                tokenize.restype = ctypes.c_void_p
                context = ctypes.c_void_p()
                source = ctypes.create_string_buffer(raw)
                start = ctypes.addressof(source)
                for index, (token, next_pos) in enumerate(offsets):
                    result = tokenize(start if index == 0 else None,
                                      initial if index == 0 else continuation, ctypes.byref(context))
                    self.assertEqual(result, None if token is None else start + token)
                    self.assertEqual(context.value, start + next_pos)
                self.assertEqual(source.raw[:len(raw)], edited)

    def test_mapped_pe_crt_c_locale_case_insensitive_comparisons(self):
        cases = (
            ("_stricmp", "AbC", "aBc", None, 0),
            ("_stricmp", "_", "A", None, -1),
            ("_stricmp", "\xff", "a", None, 1),
            ("_strnicmp", "abcX", "ABCy", 3, 0),
            ("_strnicmp", "abc", "ABCD", 5, -1),
            ("_strnicmp", "b", "A", 0, 0),
            ("_wcsnicmp", "GameZ", "gAMEa", 5, 1),
            ("_wcsnicmp", "\u00c4", "\u00e4", 1, -1),
            ("wcscoll", "A", "a", None, -1),
            ("wcscoll", "\u00c4", "\u00e4", None, -1),
            ("_wcsicoll", "A", "a", None, 0),
            ("_wcsicoll", "_", "A", None, -1),
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "crt-compare.exe"
            path.write_bytes(make_folded_compare_fixture((*CRT_FOLDED_COMPARE, *CRT_WIDE_AND_BOUNDED[2:]), cases))
            image, mapped = map_image(path)
            check_code_targets(image, image.entry)
            exports = win32_bindings(self.library.riko_win32_export, crt=True)
            bindings = resolve_imports(image.imports, exports)
            with load_fixture(image, mapped, lambda base: patch_image(mapped, image, base, bindings)) as base:
                result = self.library.riko_start_mapped_fixture(
                    base, image.entry, (ctypes.c_size_t * 0)(), 0, FILE_HOST(), 0x2000, 0x800,
                )
                self.assertEqual(result, 0)
                actual = (ctypes.c_int32 * len(cases)).from_address(base + 0x2340)
                signs = [(value > 0) - (value < 0) for value in actual]
            self.assertEqual(signs, [case[-1] for case in cases])
        if sys.platform == "win32":
            crt = ctypes.CDLL("ucrtbase")
            crt._create_locale.argtypes = [ctypes.c_int, ctypes.c_char_p]
            crt._create_locale.restype = ctypes.c_void_p
            crt._free_locale.argtypes = [ctypes.c_void_p]
            crt._free_locale.restype = None
            locale = crt._create_locale(0, b"C")  # UCRT LC_ALL
            self.assertTrue(locale)
            try:
                for name, left, right, limit, expected in cases:
                    with self.subTest(name=name, left=left, right=right, limit=limit):
                        compare = getattr(crt, "_" + name.lstrip("_") + "_l")
                        text_type = ctypes.c_wchar_p if name.lstrip("_").startswith("wcs") else ctypes.c_char_p
                        if text_type is ctypes.c_char_p:
                            left, right = left.encode("latin-1"), right.encode("latin-1")
                        sizes = [] if limit is None else [ctypes.c_size_t]
                        args = [] if limit is None else [limit]
                        compare.argtypes = [text_type, text_type, *sizes, ctypes.c_void_p]
                        reference = compare(left, right, *args, locale)
                        self.assertEqual((reference > 0) - (reference < 0), expected)
            finally:
                crt._free_locale(locale)

    def test_native_pe_create_file2_reads_extended_parameters_from_readonly_memory(self):
        self.check_native_file_calls(extended_open=True)

    def test_mapped_slist_initializes_exactly_one_aligned_header(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = Path(directory) / "slist-test.exe"
            fixture.write_bytes(make_slist_fixture((SLIST_INIT, WIN32_SYMBOLS[2])))
            image, mapped = map_image(fixture)
            check_code_targets(image, image.entry)
            exports = win32_bindings(self.library.riko_win32_export)
            self.assertEqual(exports[("kernel32.dll", "InitializeSListHead")], exports[SLIST_INIT])
            bindings = resolve_imports(image.imports, exports)
            with load_fixture(image, mapped, lambda base: patch_image(mapped, image, base, bindings)) as base:
                begin = base + 0x233f
                ctypes.memset(begin, 0xa5, 34)
                rc = self.library.riko_start_mapped_fixture(
                    base, image.entry, (ctypes.c_size_t * 0)(), 0, FILE_HOST(), 0x2000, 0x800,
                )
                self.assertEqual(rc, 998)
                observed = ctypes.string_at(begin, 34)
                self.assertEqual(observed, b"\xa5" + bytes(16) + b"\xa5" * 17)
            if sys.platform == "win32":
                raw = ctypes.create_string_buffer(64)
                head = (ctypes.addressof(raw) + 16) & ~15
                ctypes.memset(head - 1, 0xa5, 34)
                reference = ctypes.WinDLL("kernel32").InitializeSListHead
                reference.argtypes = [ctypes.c_void_p]
                reference.restype = None
                reference(head)
                self.assertEqual(ctypes.string_at(head - 1, 34), observed)

    def check_native_file_calls(self, *, extended_open=False):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            asset = root / "sample.bin"
            contents = b"synthetic-XBOX"
            asset.write_bytes(contents)
            fixture = root / "file-test.exe"
            imports = (CREATE_FILE2, *FILE_SYMBOLS[1:]) if extended_open else FILE_SYMBOLS
            fixture.write_bytes(make_file_fixture(imports, extended_open=extended_open))
            image, mapped = map_image(fixture)
            check_code_targets(image, image.entry, *image.tls.callbacks)
            bindings = resolve_imports(image.imports, win32_bindings(self.library.riko_win32_export, files=True))
            callbacks = (ctypes.c_size_t * len(image.tls.callbacks))(*image.tls.callbacks)
            with load_fixture(image, mapped, lambda base: patch_image(mapped, image, base, bindings)) as base:
                rw_memory = (ctypes.c_uint8 * 0x800).from_address(base + 0x2000)
                read_only = (ctypes.c_uint8 * 0x200).from_address(base + 0x3000)
                errors, guest_error, events = [], [], []
                file_calls = FileCalls(AssetFiles(root), rw_memory, base + 0x2000, guest_error.append,
                                       read_only=[(base + 0x3000, read_only)])

                @FILE_HOST
                def dispatch(operation, parameters, count, error_out):
                    try:
                        events.append(operation)
                        args = parameters[:count]
                        if operation == 10:
                            args[1] = ctypes.c_int64(args[1]).value
                        guest_error.clear()
                        key = CREATE_FILE2 if operation == CREATE_FILE2_CALL else FILE_SYMBOLS[operation - 7]
                        value = file_calls.exports[key](*args)
                        if guest_error:
                            error_out[0] = guest_error[-1]
                        return value
                    except Exception as exc:
                        errors.append(exc)
                        error_out[0] = 1
                        return INVALID_HANDLE if operation in (7, CREATE_FILE2_CALL) else 0

                result = self.library.riko_start_mapped_fixture(
                    base, image.entry, callbacks, len(callbacks), dispatch, 0x2000, 0x800,
                )
                if errors:
                    raise errors[0]
                self.assertEqual(result, ERROR_INVALID_HANDLE)
                self.assertEqual(events, [CREATE_FILE2_CALL if extended_open else 7, 9, 10, 8, 11, 8])
                self.assertEqual(struct.unpack_from("<QQIIII", rw_memory, 0x348),
                                 (len(contents), len(contents) - 4, 4, 1, 0, 0))
                self.assertEqual(bytes(rw_memory[0x370:0x378]), b"XBOX\0\0\0\0")
                unbound = self.library.riko_start_mapped_fixture(
                    base, image.entry, callbacks, len(callbacks), FILE_HOST(), 0x2000, 0x800,
                )
                self.assertEqual(unbound, ERROR_NOT_SUPPORTED)
                self.assertEqual(len(events), 6)
            self.assertEqual(asset.read_bytes(), contents)


if __name__ == "__main__":
    unittest.main()
