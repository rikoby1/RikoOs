import struct
import unittest
from concurrent.futures import ThreadPoolExecutor

from runtime.guest import SystemCalls, install_tls, patch_image, resolve_imports
from runtime.import_inventory import summarize
from runtime.pe_image import Image, Import, Tls


class GuestTests(unittest.TestCase):
    def test_tls_index_and_per_thread_seed(self):
        mapped = bytearray(b"head" + bytes(8))
        tls = Tls(0, 4, 2, 4, ())
        self.assertEqual(install_tls(mapped, tls, 7), b"head\0\0")
        self.assertEqual(struct.unpack_from("<I", mapped, 4)[0], 7)

    def test_bind_relocate_and_preserve_delay_slot(self):
        by_name = Import("TEST.DLL", "Entry", None, 16)
        by_ordinal = Import("test.dll", None, 31, 24)
        delayed = Import("other.dll", "Later", None, 32)
        image = Image(0x1000, 64, 0, (), (by_name, by_ordinal), (delayed,), (8,), None)
        mapped = bytearray(64)
        struct.pack_into("<Q", mapped, 8, 0x1020)
        exports = {("test.dll", "Entry"): 0x9000, ("test.dll", 31): 0x9008}
        with self.assertRaisesRegex(ValueError, "Unresolved"):
            resolve_imports((by_name, by_ordinal, delayed), exports)
        bindings = resolve_imports(image.imports, exports)
        patch_image(mapped, image, 0x3000, bindings)
        self.assertEqual(struct.unpack_from("<QQQQ", mapped, 8), (0x3020, 0x9000, 0x9008, 0))

    def test_system_call_time_output_and_error_isolation(self):
        memory = {}
        calls = SystemCalls(memory.__setitem__)
        profile = "api-ms-win-core-profile-l1-1-0.dll"
        self.assertEqual(calls.exports[profile, "QueryPerformanceFrequency"](16), 1)
        self.assertEqual(struct.unpack("<Q", memory[16])[0], 1_000_000_000)
        calls.exports[profile, "QueryPerformanceCounter"](24)
        calls.exports[profile, "QueryPerformanceCounter"](32)
        self.assertLessEqual(struct.unpack("<Q", memory[24]), struct.unpack("<Q", memory[32]))
        calls.set_last_error(17)
        with ThreadPoolExecutor(max_workers=1) as worker:
            self.assertEqual(worker.submit(calls.get_last_error).result(), 0)
        self.assertEqual(calls.get_last_error(), 17)

    def test_inventory_counts_and_keeps_unknowns_visible(self):
        imports = (Import("API-MS-WIN-CORE-PROFILE-L1-1-0.DLL", "QueryPerformanceCounter", None, 0),
                   Import("d3d12_xs.dll", None, 1, 8), Import("unknown.dll", None, 1, 16))
        report = summarize(imports)
        self.assertEqual(report["synthetic_system_calls"], 1)
        self.assertEqual(report["categories"]["unclassified"],
                         {"imports": 1, "dlls": 1, "native_win32_candidates": 0})
        self.assertEqual(report["categories"]["win32_core"]["native_win32_candidates"], 1)
