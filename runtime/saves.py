"""Durable local save slots. Callers supply an existing, verified RikoOS-Data directory."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import struct
import tempfile
import time
from contextlib import closing, contextmanager

MAX_SAVE = 32 * 1024 * 1024
HISTORY = 4
MAGIC = b"RIKOSV01"


def checked_slot(slot):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", slot):
        raise ValueError("Geçersiz kayıt yuvası")
    return slot


class SaveStore:
    def __init__(self, data):
        data = Path(data)
        if data.name != "RikoOS-Data" or data.is_symlink() or not data.is_dir():
            raise ValueError("Bağlanmış RikoOS-Data klasörü gerekli")
        self.folder = data.resolve(strict=True)
        self.identity = self.folder.stat()
        self.db = self.folder / "saves.sqlite3"
        with self.connect(create=True) as con, con:
            version = con.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, 1):
                raise ValueError("Bilinmeyen kayıt sürümü")
            con.execute("""CREATE TABLE IF NOT EXISTS saves(
                revision INTEGER PRIMARY KEY AUTOINCREMENT, slot TEXT NOT NULL,
                created_ns INTEGER NOT NULL, digest BLOB NOT NULL, data BLOB NOT NULL
            )""")
            con.execute("CREATE INDEX IF NOT EXISTS by_slot ON saves(slot, revision)")
            con.execute("PRAGMA user_version=1")

    @contextmanager
    def connect(self, create=False):
        if not os.path.samestat(self.identity, self.folder.stat()):
            raise OSError("Kayıt aygıtı değişti")
        if any(Path(str(self.db) + suffix).is_symlink()
               for suffix in ("", "-journal", "-shm", "-wal")):
            raise ValueError("Kayıt dosyası bağlantı olamaz")
        mode = "rwc" if create else "rw"
        with closing(sqlite3.connect(self.db.as_uri() + "?mode=" + mode, uri=True, timeout=5)) as con:
            # EXTRA also requests a directory sync after rollback-journal unlink on supported hosts.
            con.execute("PRAGMA synchronous=EXTRA")
            con.execute("PRAGMA journal_mode=DELETE")
            yield con

    def write(self, slot, data):
        checked_slot(slot)
        if not isinstance(data, bytes) or len(data) > MAX_SAVE:
            raise ValueError("Geçersiz kayıt boyutu")
        digest = hashlib.sha256(data).digest()
        with self.connect() as con, con:
            row = con.execute("INSERT INTO saves(slot,created_ns,digest,data) VALUES(?,?,?,?)",
                              (slot, time.time_ns(), digest, data)).lastrowid
            con.execute("""DELETE FROM saves WHERE slot=? AND revision NOT IN (
                SELECT revision FROM saves WHERE slot=? ORDER BY revision DESC LIMIT ?
            )""", (slot, slot, HISTORY))
            return row

    def read(self, slot, revision=None):
        query = "SELECT digest,data FROM saves WHERE slot=?"
        args = [checked_slot(slot)]
        if revision is not None:
            query += " AND revision=?"
            args.append(revision)
        with self.connect() as con:
            row = con.execute(query + " ORDER BY revision DESC LIMIT 1", args).fetchone()
        if row is None:
            raise KeyError("Kayıt bulunamadı")
        digest, data = row
        if hashlib.sha256(data).digest() != digest:
            raise ValueError("Kayıt bütünlüğü bozuk")
        return data

    def entries(self):
        with self.connect() as con:
            con.row_factory = sqlite3.Row
            return [dict(row) for row in con.execute(
                "SELECT slot,revision,created_ns,length(data) AS bytes FROM saves ORDER BY slot,revision DESC")]

    def restore(self, slot, revision):
        return self.write(slot, self.read(slot, revision))

    def export(self, slot, dest):
        data = self.read(slot)
        dest = Path(dest)
        # Publish only complete exports and preserve any existing file.
        with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as f:
            tmp = Path(f.name)
        try:
            with tmp.open("wb") as out:
                out.write(MAGIC + struct.pack("<Q", len(data)) + hashlib.sha256(data).digest())
                out.write(data)
                out.flush()
                os.fsync(out.fileno())
            # Atomic create-if-absent on the supported backup filesystems (NTFS/ext4).
            os.link(tmp, dest)
            if os.name == "posix":
                fd = os.open(dest.parent, os.O_DIRECTORY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
        finally:
            tmp.unlink(missing_ok=True)

    def import_file(self, slot, src):
        with Path(src).open("rb") as f:
            header = f.read(48)
            if len(header) != 48 or header[:8] != MAGIC:
                raise ValueError("Geçersiz yedek başlığı")
            length = struct.unpack("<Q", header[8:16])[0]
            if length > MAX_SAVE:
                raise ValueError("Yedek sınırı aşıldı")
            data = f.read(length + 1)
        if len(data) != length or hashlib.sha256(data).digest() != header[16:]:
            raise ValueError("Yedek bütünlüğü bozuk")
        return self.write(slot, data)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("data_root", type=Path)
    sub = parser.add_subparsers(dest="op", required=True)
    sub.add_parser("list")
    for op in ("import", "export", "restore"):
        cmd = sub.add_parser(op)
        cmd.add_argument("slot")
        if op == "restore":
            cmd.add_argument("revision", type=int)
        else:
            cmd.add_argument("file", type=Path)
    args = parser.parse_args()
    store = SaveStore(args.data_root)
    if args.op == "list":
        print(json.dumps(store.entries(), ensure_ascii=False))
    elif args.op == "restore":
        print(store.restore(args.slot, args.revision))
    elif args.op == "export":
        store.export(args.slot, args.file)
    else:
        print(store.import_file(args.slot, args.file))


if __name__ == "__main__":
    main()
