from pathlib import Path
import os
import struct
import tempfile
import unittest

from runtime.asset_files import AssetFiles
from runtime.file_calls import (
    ERROR_ACCESS_DENIED, ERROR_INVALID_HANDLE, ERROR_INVALID_PARAMETER, ERROR_NOT_SUPPORTED,
    FILE_SHARE_READ, GENERIC_READ, INVALID_HANDLE, OPEN_EXISTING, FileCalls,
)


class FileCallTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        (root / "Data.bin").write_bytes(b"scarlett")
        self.memory = bytearray(256)
        self.base = 0x1000
        self.errors = []
        self.fs = FileCalls(AssetFiles(root), self.memory, self.base, self.errors.append)
        path = "d:\\data.BIN\0".encode("utf-16-le")
        self.memory[:len(path)] = path

    def open(self, access=GENERIC_READ):
        return self.fs.create_file(self.base, access, FILE_SHARE_READ, 0, OPEN_EXISTING, 0, 0)

    def test_synchronous_read_seek_and_file_size(self):
        handle = self.open()
        self.assertNotEqual(handle, INVALID_HANDLE)
        self.addCleanup(self.fs.close, handle)
        size, data, read = (self.base + offset for offset in (64, 128, 200))
        self.assertEqual(self.fs.file_size(handle, size), 1)
        self.assertEqual(struct.unpack_from("<Q", self.memory, 64)[0], 8)
        self.assertEqual(self.fs.seek(handle, -3, size, os.SEEK_END), 1)
        self.assertEqual(self.fs.read_file(handle, data, 6, read, 0), 1)
        self.assertEqual(self.memory[128:134], b"ett\0\0\0")
        self.assertEqual(struct.unpack_from("<I", self.memory, 200)[0], 3)
        self.assertEqual(self.fs.read_file(handle, data, 6, read, 0), 1)
        self.assertEqual(struct.unpack_from("<I", self.memory, 200)[0], 0)

    def test_invalid_output_does_not_advance_file(self):
        handle = self.open()
        self.addCleanup(self.fs.close, handle)
        self.assertEqual(self.fs.read_file(handle, self.base + 255, 8, self.base + 64, 0), 0)
        self.assertEqual(self.errors[-1], ERROR_INVALID_PARAMETER)
        self.assertEqual(self.fs.read_file(handle, self.base + 128, 1, self.base + 64, 0), 1)
        self.assertEqual(self.memory[128], ord("s"))

    def test_rejects_write_and_overlapped_and_stale_handle(self):
        self.assertEqual(self.open(access=0x40000000), INVALID_HANDLE)
        self.assertEqual(self.errors[-1], ERROR_ACCESS_DENIED)
        handle = self.open()
        self.assertEqual(self.fs.read_file(handle, self.base + 128, 1, self.base + 64, 1), 0)
        self.assertEqual(self.errors[-1], ERROR_NOT_SUPPORTED)
        self.assertEqual(self.fs.close(handle), 1)
        self.assertEqual(self.fs.close(handle), 0)
        self.assertEqual(self.errors[-1], ERROR_INVALID_HANDLE)

    def test_readonly_guest_name_region_cannot_receive_output(self):
        read_only = self.base + 0x1000
        names = "D:\\Data.bin\0".encode("utf-16-le")
        fs = FileCalls(self.fs.assets, self.memory, self.base, self.errors.append,
                       read_only=[(read_only, names)])
        handle = fs.create_file(read_only, GENERIC_READ, FILE_SHARE_READ, 0, OPEN_EXISTING, 0, 0)
        self.assertNotEqual(handle, INVALID_HANDLE)
        self.addCleanup(fs.close, handle)
        self.assertEqual(fs.read_file(handle, read_only, 1, self.base + 64, 0), 0)
        self.assertEqual(self.errors[-1], ERROR_INVALID_PARAMETER)
        self.assertEqual(fs.read_file(handle, self.base + 128, 1, self.base + 64, 0), 1)
        self.assertEqual(self.memory[128], ord("s"))

    def test_create_file2_checks_extended_options_before_open(self):
        def open_with(parameters, access=GENERIC_READ):
            return self.fs.create_file2(self.base, access, FILE_SHARE_READ, OPEN_EXISTING, parameters)

        handle = open_with(0)
        self.assertNotEqual(handle, INVALID_HANDLE)
        self.assertEqual(self.fs.close(handle), 1)
        for parameters, size, attributes, flags, qos, security, template, access, error in (
            (240, 32, 0, 0, 0, 0, 0, GENERIC_READ, ERROR_INVALID_PARAMETER),
            (64, 24, 0, 0, 0, 0, 0, GENERIC_READ, ERROR_INVALID_PARAMETER),
            (64, 32, 0, 0x40000000, 0, 0, 0, GENERIC_READ, ERROR_NOT_SUPPORTED),
            (64, 32, 0x100, 0, 0, 0, 0, GENERIC_READ, ERROR_NOT_SUPPORTED),
            (64, 32, 0, 0, 1, 0, 0, GENERIC_READ, ERROR_NOT_SUPPORTED),
            (64, 32, 0, 0, 0, 1, 0, GENERIC_READ, ERROR_NOT_SUPPORTED),
            (64, 32, 0, 0, 0, 0, 1, GENERIC_READ, ERROR_NOT_SUPPORTED),
            (64, 32, 0, 0, 0, 0, 0, 0x40000000, ERROR_ACCESS_DENIED),
        ):
            with self.subTest(parameters=parameters, size=size, flags=flags, error=error):
                struct.pack_into("<IIIIQQ", self.memory, 64, size, attributes, flags, qos, security, template)
                self.assertEqual(open_with(self.base + parameters, access), INVALID_HANDLE)
                self.assertEqual(self.errors[-1], error)
