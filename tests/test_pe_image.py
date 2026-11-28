import struct
import tempfile
from pathlib import Path
import unittest

from runtime.guest import patch_image, resolve_imports
from runtime.pe_image import map_image, read_image
from runtime.startup_check import summarize_startup


class ImageTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "fixture.exe"
        self.data = bytearray(0x400)
        self.data[:2] = b"MZ"
        struct.pack_into("<I", self.data, 0x3c, 0x80)
        struct.pack_into("<4sHHIIIHH", self.data, 0x80, b"PE\0\0", 0x8664, 2, 0, 0, 0, 0xf0, 2)
        struct.pack_into("<H", self.data, 0x98, 0x20b)
        struct.pack_into("<I", self.data, 0x98 + 16, 0x1004)
        struct.pack_into("<Q", self.data, 0x98 + 24, 0x140000000)
        struct.pack_into("<II", self.data, 0x98 + 56, 0x3000, 0x200)
        struct.pack_into("<8sIIIIIIHHI", self.data, 0x188, b".text", 32, 0x1000,
                         0x200, 0x200, 0, 0, 0, 0, 0x60000020)
        struct.pack_into("<8sIIIIIIHHI", self.data, 0x1b0, b".bss", 64, 0x2000,
                         0, 0, 0, 0, 0, 0, 0xc0000080)

    def image(self):
        self.path.write_bytes(self.data)
        return read_image(self.path)

    def test_startup_metadata_and_blockers(self):
        self.with_imports()
        self.directory(3, 0x1048, 12)
        self.directory(10, 0x10d0, 0x94)
        struct.pack_into("<I", self.data, 0x2d0, 0x94)
        struct.pack_into("<Q", self.data, 0x328, 0x140002008)
        struct.pack_into("<I", self.data, 0x360, 0x100)
        image = self.image()
        self.assertEqual(image.load_config.security_cookie_rva, 0x2008)
        report = summarize_startup(image)
        self.assertEqual(report["execution"], "blocked")
        self.assertEqual(report["unwind_entries"], 1)
        self.assertTrue(report["load_configuration"]["security_cookie"])
        self.assertEqual(report["imports"]["unresolved"], {"unclassified": 2})
        self.assertNotIn("unresolved_imports", report)
        details = summarize_startup(image, details=True)["unresolved_imports"]
        self.assertEqual([entry["symbol"] for entry in details], ["Start", 42])

    def test_malformed_startup_directory(self):
        self.directory(3, 0x1008, 11)
        with self.assertRaisesRegex(ValueError, "exception directory"):
            self.image()
        self.directory(3, 0, 0)
        self.directory(10, 0x1008, 8)
        struct.pack_into("<I", self.data, 0x208, 12)
        with self.assertRaisesRegex(ValueError, "load configuration size"):
            self.image()

    def test_plan_covers_raw_padding_and_zero_fill(self):
        image = self.image()
        self.assertEqual(image.entry, 0x1004)
        self.assertEqual(image.sections[0].raw_size, 0x200)
        self.assertEqual(image.sections[0].virtual_size, 32)
        self.assertEqual(image.sections[1].raw_size, 0)

    def test_truncated_backing_file(self):
        del self.data[-1:]
        with self.assertRaisesRegex(ValueError, "backing file"):
            self.image()

    def test_overlapping_virtual_sections(self):
        struct.pack_into("<I", self.data, 0x1b0 + 12, 0x1010)
        with self.assertRaisesRegex(ValueError, "Overlapping"):
            self.image()

    def test_rejects_entry_in_raw_padding(self):
        struct.pack_into("<I", self.data, 0x98 + 16, 0x1040)
        with self.assertRaisesRegex(ValueError, "executable section"):
            self.image()

    def with_imports(self, lookup=0x1060):
        struct.pack_into("<I", self.data, 0x188 + 8, 0x180)
        struct.pack_into("<I", self.data, 0x98 + 108, 2)
        struct.pack_into("<II", self.data, 0x98 + 120, 0x1020, 40)
        struct.pack_into("<IIIII", self.data, 0x220, lookup, 0, 0, 0x10a0, 0x1080)
        struct.pack_into("<QQQ", self.data, 0x260 if lookup else 0x280,
                         0x10c0, (1 << 63) + 42, 0)
        self.data[0x2a0:0x2a9] = b"Test.dll\0"
        self.data[0x2c0:0x2c8] = b"\x01\x00Start\0"

    def test_import_names_ordinals_and_iat(self):
        for lookup in (0x1060, 0):
            with self.subTest(lookup=lookup):
                self.with_imports(lookup)
                by_name, by_ordinal = self.image().imports
                self.assertEqual((by_name.dll, by_name.symbol, by_name.iat_rva),
                                 ("Test.dll", "Start", 0x1080))
                self.assertEqual((by_ordinal.symbol, by_ordinal.ordinal, by_ordinal.iat_rva),
                                 (None, 42, 0x1088))

    def test_import_rva_in_zero_fill_is_rejected(self):
        self.with_imports()
        struct.pack_into("<Q", self.data, 0x260, 0x2000)
        with self.assertRaisesRegex(ValueError, "outside file-backed"):
            self.image()

    def test_missing_import_descriptor_terminator(self):
        self.with_imports()
        struct.pack_into("<I", self.data, 0x98 + 124, 20)
        with self.assertRaisesRegex(ValueError, "descriptor terminator"):
            self.image()

    def test_missing_import_thunk_terminator(self):
        self.with_imports()
        struct.pack_into("<I", self.data, 0x220, 0x1178)
        struct.pack_into("<Q", self.data, 0x378, 0x10c0)
        with self.assertRaisesRegex(ValueError, "thunk terminator"):
            self.image()

    def test_invalid_ordinal_bits(self):
        self.with_imports()
        struct.pack_into("<Q", self.data, 0x268, (1 << 63) + 65536)
        with self.assertRaisesRegex(ValueError, "import ordinal"):
            self.image()

    def directory(self, index, rva, size):
        struct.pack_into("<I", self.data, 0x98 + 108, 16)
        struct.pack_into("<II", self.data, 0x98 + 112 + index * 8, rva, size)

    def test_delay_import_is_separate(self):
        self.with_imports()
        self.directory(1, 0, 0)
        self.directory(13, 0x1020, 64)
        struct.pack_into("<IIIIIIII", self.data, 0x220, 1, 0x10a0, 0x2000,
                         0x1080, 0x1060, 0, 0, 0)
        image = self.image()
        self.assertEqual(image.imports, ())
        self.assertEqual([item.iat_rva for item in image.delay_imports], [0x1080, 0x1088])
        struct.pack_into("<I", self.data, 0x220, 0)
        with self.assertRaisesRegex(ValueError, "delay import"):
            self.image()

    def test_dir64_relocation_targets(self):
        self.with_imports()
        self.directory(5, 0x1120, 12)
        struct.pack_into("<IIHH", self.data, 0x320, 0x1000, 12, 0xa100, 0)
        self.assertEqual(self.image().relocations, (0x1100,))
        struct.pack_into("<H", self.data, 0x32a, 0xa104)
        with self.assertRaisesRegex(ValueError, "Overlapping PE relocation"):
            self.image()

    def test_tls_template_index_and_callbacks(self):
        self.with_imports()
        self.directory(9, 0x1140, 40)
        base = 0x140000000
        struct.pack_into("<QQQQII", self.data, 0x340, base + 0x10f0, base + 0x10f4,
                         base + 0x2000, base + 0x1100, 16, 0)
        struct.pack_into("<QQ", self.data, 0x300, base + 0x1004, 0)
        tls = self.image().tls
        self.assertEqual((tls.template_rva, tls.template_size, tls.zero_fill, tls.index_rva, tls.callbacks),
                         (0x10f0, 4, 16, 0x2000, (0x1004,)))
        struct.pack_into("<Q", self.data, 0x300, base + 0x2000)
        with self.assertRaisesRegex(ValueError, "outside file-backed"):
            self.image()

    def test_map_sections_and_bind_imports(self):
        self.with_imports()
        self.data[0x37f:0x381] = b"XY"
        self.path.write_bytes(self.data)
        image, mapped = map_image(self.path)
        self.assertEqual(mapped[:0x200], self.data[:0x200])
        self.assertEqual(mapped[0x117f:0x1181], b"X\0")
        self.assertEqual(mapped[0x2000:0x2040], bytes(64))
        exports = {("test.dll", "Start"): 0x9000, ("test.dll", 42): 0x9008}
        patch_image(mapped, image, image.base, resolve_imports(image.imports, exports))
        self.assertEqual(struct.unpack_from("<QQ", mapped, 0x1080), (0x9000, 0x9008))
        self.assertEqual(self.path.read_bytes(), self.data)

    def test_map_rejects_oversized_image(self):
        self.path.write_bytes(self.data)
        with self.assertRaisesRegex(ValueError, "mapping limit"):
            map_image(self.path, max_image_size=1024)
