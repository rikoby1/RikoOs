import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from runtime.saves import HISTORY, MAX_SAVE, SaveStore


class SaveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "RikoOS-Data"
        self.root.mkdir()
        self.store = SaveStore(self.root)

    def test_restart_export_import_restore(self):
        one = self.store.write("manual", b"first")
        self.store.write("manual", b"second")
        fresh = SaveStore(self.root)
        self.assertEqual(fresh.read("manual"), b"second")
        fresh.restore("manual", one)
        p = self.root / "backup"
        fresh.export("manual", p)
        with self.assertRaises(FileExistsError):
            fresh.export("manual", p)
        fresh.import_file("auto", p)
        self.assertEqual(fresh.read("auto"), b"first")
        p.write_bytes(p.read_bytes()[:-1])
        with self.assertRaises(ValueError):
            fresh.import_file("auto", p)
        self.assertEqual(fresh.read("auto"), b"first")

    def test_partial_transaction_after_process_exit(self):
        self.store.write("auto", b"stable")
        code = """import sqlite3, sys, os
c = sqlite3.connect(sys.argv[1])
c.execute('PRAGMA cache_size=1')
c.execute('UPDATE saves SET data=zeroblob(2097152)')
os._exit(19)
"""
        result = subprocess.run([sys.executable, "-c", code, self.store.db])
        self.assertEqual(result.returncode, 19)
        self.assertEqual(SaveStore(self.root).read("auto"), b"stable")

    def test_concurrent_history_and_corruption(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda i: self.store.write("auto", bytes([i])), range(12)))
        entries = self.store.entries()
        self.assertEqual(len(entries), HISTORY)
        with self.store.connect() as con, con:
            con.execute("UPDATE saves SET data=? WHERE revision=?", (b"broken", entries[0]["revision"]))
        with self.assertRaises(ValueError):
            self.store.read("auto")
        self.store.restore("auto", entries[1]["revision"])
        self.assertEqual(len(self.store.read("auto")), 1)

    def test_disconnected_device(self):
        self.store.write("auto", b"original")
        removed = self.root.with_name("disconnected")
        self.root.rename(removed)
        with self.assertRaises(OSError):
            self.store.write("auto", b"new")
        self.root.mkdir()
        with self.assertRaises((OSError, sqlite3.Error)):
            self.store.write("auto", b"new")
        self.assertEqual(list(self.root.iterdir()), [])
        self.root.rmdir()
        removed.rename(self.root)
        self.assertEqual(self.store.read("auto"), b"original")

    def test_invalid_requests(self):
        with self.assertRaises(ValueError):
            self.store.write("../x", b"")
        with self.assertRaises(ValueError):
            self.store.write("a", bytes(MAX_SAVE + 1))
        with self.assertRaises(KeyError):
            self.store.read("missing")
