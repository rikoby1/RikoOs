"""Compile and test the synthetic x64 gateway and DirectStorage round trip."""
import ctypes
from dataclasses import replace
import os
from pathlib import Path
import platform
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib

from runtime.scarlett_storage import E_INVALIDDATA, E_PENDING, S_OK, StorageQueue
from runtime.fixture_pe import make_fixture
from runtime.guest import install_tls, patch_image, resolve_imports
from runtime.native_exports import win32_bindings
from runtime.native_image import EXECUTE, READ, WRITE, check_code_targets, load_fixture, page_permissions
from runtime.pe_image import map_image

SOURCE = Path(__file__).with_name("native_gateway.rs")
BUILD = Path(os.environ.get("RIKO_NATIVE_BUILD_DIR", SOURCE.parent.parent / "build")).resolve()
HOST = ctypes.CFUNCTYPE(ctypes.c_uint32, ctypes.c_uint32, *([ctypes.c_uint64] * 6))
ABI_ARGS = (0x123456789abcdef0, 2, 3, 4, 5, 0xfedcba9876543210)


class NativeGateway(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if platform.machine().lower() not in {"amd64", "x86_64"} or sys.platform not in {"linux", "win32"}:
            raise RuntimeError("The gateway fixture requires x86-64 Windows or Linux and rustc")
        BUILD.mkdir(parents=True, exist_ok=True)
        library = BUILD / ("native_gateway.dll" if sys.platform == "win32" else "libnative_gateway.so")
        subprocess.run(["rustc", "--edition=2021", "--crate-type=cdylib", "-C", "opt-level=2",
                        "-o", library, SOURCE], check=True)
        cls.library = ctypes.CDLL(str(library))
        cls.library.riko_run_fixture.argtypes = [HOST, ctypes.POINTER(ctypes.c_uint8)]
        cls.library.riko_run_fixture.restype = ctypes.c_uint32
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
        ]
        cls.library.riko_start_mapped_fixture.restype = ctypes.c_uint32

    def run_fixture(self, corrupt=False):
        expected = b"synthetic Scarlett storage"
        compressed = zlib.compress(expected)
        if corrupt:
            compressed = compressed[:-1]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "fixture.bin"
            path.write_bytes(b"skip" + compressed)
            region = bytearray(b"!" * len(expected))
            queue = StorageQueue({16: path}, {32: region})
            # Construct the guest request independently of the decoder format string.
            request = bytearray(0x48)
            struct.pack_into("<QQ", request, 0, 1, 32)
            struct.pack_into("<I", request, 0x18, len(region))
            struct.pack_into("<QQI", request, 0x20, 16, 4, len(compressed))
            events, markers, errors = [], [], []

            @HOST
            def dispatch(event, *args):
                events.append((event, args))
                # ctypes cannot propagate Python exceptions through this C callback.
                try:
                    if event == 0x18:
                        self.assertEqual(args[1], 0x48)
                        record = ctypes.string_at(args[0], args[1])
                        self.assertEqual(record, bytes(request))
                        queue.enqueue_request(record)
                    elif event == 0x20:
                        marker = queue.enqueue_status()
                        self.assertEqual(marker.hresult, E_PENDING)
                        self.assertEqual(region, b"!" * len(expected))
                        markers.append(marker)
                    elif event == 0x30:
                        queue.submit()
                        return markers[0].hresult
                    elif event not in (1, 2, 3):
                        self.fail(f"Unexpected fixture operation {event:#x}")
                    return S_OK
                except Exception as exc:
                    errors.append(exc)
                    return 0x80004005

            record = (ctypes.c_uint8 * 0x48).from_buffer_copy(request)
            result = self.library.riko_run_fixture(dispatch, record)
            if errors:
                raise errors[0]
            self.assertEqual([event for event, _ in events], [1, 2, 3, 0x18, 0x20, 0x30])
            self.assertEqual(events[0][1], (1, 0, 0, 0, 0, 0))
            self.assertEqual(events[1][1], events[0][1])
            self.assertEqual(events[2][1], ABI_ARGS)
            self.assertEqual(result, E_INVALIDDATA if corrupt else S_OK)
            self.assertEqual(region, b"!" * len(expected) if corrupt else expected)

    def test_guest_tls_and_storage(self):
        self.run_fixture()

    def test_corrupt_stream_reports_failure_without_writing(self):
        self.run_fixture(corrupt=True)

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
                result = self.library.riko_start_mapped_fixture(base, image.entry, array, len(array))
                self.assertEqual(result, 45 ^ 0x13572468)
                self.assertEqual(ctypes.c_uint32.from_address(base + 0x2008).value, os.getpid())
                self.assertEqual(ctypes.c_uint32.from_address(base + 0x2020).value, 9)
            self.assertEqual(file.read_bytes(), source)


if __name__ == "__main__":
    unittest.main()
