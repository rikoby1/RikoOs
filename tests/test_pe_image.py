import struct
import tempfile
from pathlib import Path
import unittest

from runtime.pe_image import read_image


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
