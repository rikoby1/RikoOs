from pathlib import Path
import os
import tempfile
import unittest

from runtime.asset_files import AssetFiles


class AssetFilesTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name) / "Game"
        (self.root / "World").mkdir(parents=True)
        self.asset = self.root / "World" / "Saha.rpf"
        self.asset.write_bytes(b"abcdef")
        self.mount = AssetFiles(self.root, max_handles=2)

    def test_case_insensitive_and_independent_file_offsets(self):
        left = self.mount.open(r"d:\WORLD\saha.rpf")
        self.addCleanup(self.mount.close, left)
        right = self.mount.open("D:/world/SAHA.RPF")
        self.addCleanup(self.mount.close, right)
        self.assertEqual(self.mount.size(left), 6)
        self.assertEqual(self.mount.read(left, 2), b"ab")
        self.assertEqual(self.mount.seek(left, -1, os.SEEK_END), 5)
        self.assertEqual(self.mount.read(left, 2), b"f")
        self.assertEqual(self.mount.read(left, 2), b"")
        self.assertEqual(self.mount.read(right, 1), b"a")
        self.assertEqual(self.asset.read_bytes(), b"abcdef")

    def test_duplicate_preserves_identity_and_has_an_independent_cursor(self):
        with self.asset.open("rb") as original:
            handle = self.mount.open(r"D:\World\Saha.rpf")
            try:
                self.assertEqual(self.mount.read(handle, 2), b"ab")
                alias = self.mount.duplicate(handle)
                self.addCleanup(self.mount.close, alias)
                with self.assertRaises(OSError):
                    self.mount.duplicate(handle)
                self.assertEqual(self.mount.read(alias, 1), b"a")
                self.assertEqual(self.mount.read(handle, 2), b"cd")
                self.assertEqual(self.mount.storage_source(handle).read_at(3, 2), b"de")
            finally:
                self.mount.close(handle)
            self.assertEqual(self.mount.read(alias, 2), b"bc")
            self.assertEqual(original.read(), b"abcdef")

    def test_deny_traversal_and_other_root(self):
        for path in (r"C:\Windows\system.ini", r"D:\World\..\private.bin",
                     r"D:\World\Saha.rpf:stream", "D:World/Saha.rpf", r"\\server\share"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.mount.open(path)

    @unittest.skipUnless(os.name == "posix", "Linux no-follow path test")
    def test_symlink_to_other_file_is_denied(self):
        outside = self.root.parent / "outside"
        outside.write_bytes(b"outside")
        (self.root / "escape").symlink_to(outside)
        with self.assertRaises(OSError):
            self.mount.open(r"D:\escape")

    def test_stale_handles_are_rejected_and_not_reused(self):
        handle = self.mount.open(r"D:\World\Saha.rpf")
        self.mount.close(handle)
        with self.assertRaises(ValueError):
            self.mount.read(handle, 1)
        fresh = self.mount.open(r"D:\World\Saha.rpf")
        self.addCleanup(self.mount.close, fresh)
        self.assertNotEqual(fresh, handle)
        with self.assertRaises(ValueError):
            self.mount.seek(fresh, -1, os.SEEK_SET)
        self.assertEqual(self.mount.read(fresh, 1), b"a")
