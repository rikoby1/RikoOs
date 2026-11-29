from dataclasses import replace
from pathlib import Path
import struct
import tempfile
import unittest

from runtime.dependencies import dependency_report
from runtime.fixture_pe import make_export_library, make_fixture, make_unwind_fixture
from runtime.pe_image import Import, map_image, map_library, read_image, read_library
from runtime.native_exports import UNWIND_LOOKUP
from runtime.startup_check import stage_image, startup_unwind


class DependencyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.exe = self.root / "test.exe"
        self.exe.write_bytes(make_fixture())

    def library(self, name, **options):
        path = self.root / name
        path.write_bytes(make_export_library(**options))
        return path

    def test_amd64_dll_metadata_and_nonexecutable_mapping(self):
        path = self.library("FiXtUrE.dll")
        image, mapped = map_library(path)
        self.assertEqual(image.entry, 0)
        self.assertEqual(image.exports["Hash"], image.exports[17])
        self.assertEqual(image.exports[19].rva, 0x1060)
        self.assertNotIn(18, image.exports)
        self.assertEqual(mapped[0x1060], 0xb8)
        with self.assertRaisesRegex(ValueError, "image flags"):
            read_image(path)
        with self.assertRaisesRegex(ValueError, "image flags"):
            read_library(self.exe)
        report = dependency_report(self.exe, read_image(self.exe))
        self.assertEqual(report["direct"], {"local_export": 1, "native_candidate": 1})

    def test_forwarded_ordinal_and_forwarder_cycle(self):
        self.library("fixture.dll", forwarder="second.#19")
        self.library("second.dll")
        report = dependency_report(self.exe, read_image(self.exe))
        self.assertEqual(report["direct"], {"local_forwarder": 1, "native_candidate": 1})
        self.assertEqual(report["adjacent_modules_parsed"], 2)
        self.library("fixture.dll", forwarder="second.Hash")
        self.library("second.dll", forwarder="fixture.Hash")
        report = dependency_report(self.exe, read_image(self.exe))
        self.assertEqual(report["direct"], {"forwarder_cycle": 1, "native_candidate": 1})

    def test_transitive_unresolved_dll_and_bad_named_export(self):
        path = self.library("fixture.dll")
        source = bytearray(path.read_bytes())
        # Restore the original fixture's descriptor for its dependency on fixture.dll.
        struct.pack_into("<II", source, 0x98 + 120, 0x2140, 40)
        struct.pack_into("<IIIII", source, 0x540, 0x2090, 0, 0, 0x20a0, 0x2080)
        source[0x554:0x568] = bytes(20)
        path.write_bytes(source)
        image = read_image(self.exe)
        image = replace(image, imports=(*image.imports, Import("fixture.dll", "Absent", None, 0x2088)))
        report = dependency_report(self.exe, image)
        self.assertEqual(report["transitive"], {"local_export": 1})
        self.assertEqual(report["direct"]["missing_export"], 1)
        struct.pack_into("<H", source, 0x5b8, 1)
        path.write_bytes(source)
        report = dependency_report(self.exe, image)
        self.assertEqual(report["rejected_modules"], {"unreadable_or_invalid_pe": 1})


    def test_relocated_exe_stages_tls_without_touching_disk_or_iat(self):
        original = self.exe.read_bytes()
        image, mapped = map_image(self.exe)
        report = stage_image(image, mapped)
        self.assertEqual(report, {
            "mode": "non_executable",
            "relocation_exercised": True,
            "tls_template_bytes": 6,
            "tls_callback_addresses_checked": 2,
            "unbound_iat_slots_preserved": 2,
        })
        self.assertEqual(self.exe.read_bytes(), original)

    def test_startup_unwind_identifies_a_handler_and_rejects_an_unsorted_table(self):
        self.exe.write_bytes(make_unwind_fixture((UNWIND_LOOKUP,)))
        image, mapped = map_image(self.exe)
        mapped[0x3018] = 0x19
        struct.pack_into("<I", mapped, 0x301c, 0x1080)
        report = startup_unwind(image, mapped)
        self.assertEqual(report["entry"], {"status": "metadata_parsed", "records": 1,
                                           "exception_handler": True, "termination_handler": True})
        self.assertEqual(report["tls_1"], {"status": "no_runtime_function"})

        self.exe.write_bytes(make_unwind_fixture((UNWIND_LOOKUP,), unsorted=True))
        image, mapped = map_image(self.exe)
        with self.assertRaisesRegex(ValueError, "Unsorted"):
            startup_unwind(image, mapped)

    def test_staging_rejects_unrelocated_callback_tables(self):
        image, mapped = map_image(self.exe)
        image = replace(image, relocations=tuple(rva for rva in image.relocations if rva != 0x20f0))
        with self.assertRaisesRegex(ValueError, "TLS callback array"):
            stage_image(image, mapped)


    def test_missing_dependencies_are_classified_by_provider_and_importer(self):
        path = self.library("fixture.dll")
        source = bytearray(path.read_bytes())
        struct.pack_into("<II", source, 0x98 + 120, 0x2140, 40)
        struct.pack_into("<IIIII", source, 0x540, 0x2090, 0, 0, 0x20a0, 0x2080)
        source[0x554:0x568] = bytes(20)
        dll = b"api-ms-win-crt-math-l1-1-0.dll\0"
        source[0x4a0:0x4a0 + len(dll)] = dll
        struct.pack_into("<Q", source, 0x490, 0x2128)
        source[0x528:0x531] = b"\0\0custom\0"
        path.write_bytes(source)
        report = dependency_report(self.exe, read_image(self.exe), details=True)
        self.assertEqual(report["missing_by_family"]["adjacent"], {"crt.math": 1})
        self.assertEqual(report["missing_by_importer"]["adjacent"], {"fixture.dll": 1})
        row = report["imports"][-1]
        self.assertEqual((row["importer"], row["symbol"], row["outcome"]), ("fixture.dll", "custom", "missing_provider"))
        self.assertNotIn("imports", dependency_report(self.exe, read_image(self.exe)))
