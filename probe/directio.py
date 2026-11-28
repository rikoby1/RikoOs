"""QD1 file reads, bypassing the OS page cache; no raw disk handle or writes."""
from contextlib import contextmanager
import ctypes as c
import math
import mmap
import os
import random
import time


@contextmanager
def reader(path, block):
    if os.name == "nt":
        from ctypes import wintypes as w
        from winprobe import k
        # FILE_FLAG_NO_BUFFERING; buffered device/bridge firmware may still cache.
        h = k.CreateFileW(str(path), 0x80000000, 7, None, 3, 0x20000000, None)
        if h == c.c_void_p(-1).value:
            raise c.WinError(c.get_last_error())
        k.VirtualAlloc.argtypes = [c.c_void_p, c.c_size_t, w.DWORD, w.DWORD]
        k.VirtualAlloc.restype = c.c_void_p
        k.VirtualFree.argtypes = [c.c_void_p, c.c_size_t, w.DWORD]
        k.SetFilePointerEx.argtypes = [w.HANDLE, c.c_longlong, c.c_void_p, w.DWORD]
        k.ReadFile.argtypes = [w.HANDLE, c.c_void_p, w.DWORD, c.POINTER(w.DWORD), c.c_void_p]
        buf = None
        try:
            buf = k.VirtualAlloc(None, block, 0x3000, 4)
            if not buf:
                raise c.WinError(c.get_last_error())
            def read(offset, length):
                n = w.DWORD()
                if not k.SetFilePointerEx(h, offset, None, 0) or not k.ReadFile(h, buf, length, c.byref(n), None):
                    raise c.WinError(c.get_last_error())
                if n.value != length:
                    raise OSError("short direct read")
            yield read
        finally:
            if buf:
                k.VirtualFree(buf, 0, 0x8000)
            k.CloseHandle(h)
    else:
        fd = os.open(path, os.O_RDONLY | os.O_DIRECT | os.O_NOFOLLOW)
        try:
            with mmap.mmap(-1, block) as buf:
                def read(offset, length):
                    with memoryview(buf)[:length] as view:
                        if os.preadv(fd, [view], offset) != length:
                            raise OSError("short direct read")
                yield read
        finally:
            os.close(fd)


def measure(path):
    size = path.stat().st_size
    mib, sector = 1024 ** 2, 4096
    blocks = min(64, size // mib)
    if not blocks:
        raise ValueError("sample file must be at least 1 MiB")
    rng = random.Random(513)
    offsets = rng.sample(range(size // sector), min(64, size // sector))
    with reader(path, mib) as read:
        start = time.perf_counter_ns()
        for i in range(blocks):
            read(i * mib, mib)
        elapsed = time.perf_counter_ns() - start
        times = []
        for index in offsets:
            start = time.perf_counter_ns()
            read(index * sector, sector)
            times.append((time.perf_counter_ns() - start) / 1e6)
    ordered = sorted(times)
    return {"file": path.name, "file_bytes": size, "queue_depth": 1,
            "mode": "FILE_FLAG_NO_BUFFERING" if os.name == "nt" else "O_DIRECT",
            "sequential_block_bytes": mib, "sequential_read_bytes": blocks * mib,
            "sequential_elapsed_ns": elapsed, "sequential_MiB_s": blocks * 1e9 / elapsed,
            "random_block_bytes": sector, "random_seed": 513, "random_latency_ms": times,
            "random_p50_ms": ordered[math.ceil(.5 * len(times)) - 1],
            "random_p95_ms": ordered[math.ceil(.95 * len(times)) - 1]}
