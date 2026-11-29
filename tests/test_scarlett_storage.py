import ctypes as c
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from pathlib import Path
import os
import tempfile
import unittest
from unittest.mock import patch
import zlib

from runtime.asset_files import AssetFiles, InvalidAssetHandle
from runtime.pages import PAGE_SIZE, PageMemory
from runtime.scarlett_storage import (
    E_INVALIDARG, E_INVALIDDATA, E_NOTIMPL, E_OUTOFMEMORY, E_PENDING, PAGE_DESTINATION, S_OK, StorageQueue,
)
from runtime.stream import read_file_at, read_request


class GuestRequest(c.LittleEndianStructure):
    _fields_ = [
        ("options", c.c_uint64), ("destination", c.c_uint64),
        ("page_offset", c.c_uint64), ("destination_size", c.c_uint32),
        ("file", c.c_uint64), ("offset", c.c_uint64), ("source_size", c.c_uint32),
        ("intermediate", c.c_uint32), ("tag", c.c_uint64), ("name", c.c_uint64),
    ]


def record(offset, size, capacity=16, flags=0, target=0x1000, page_offset=0, tag=0):
    return bytes(GuestRequest(flags, target, page_offset, capacity, 0x2000, offset, size, 0, tag, 0))


class ScarlettStorageTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.file = Path(directory.name) / "fixture"
        self.compressed = zlib.compress(b"1234567890123456")
        self.file.write_bytes(b"abcd" + self.compressed)
        self.buf = bytearray(b"!" * 16)
        self.queue = StorageQueue({0x2000: self.file}, {0x1000: self.buf})

    def test_layout_and_submit_boundary(self):
        self.assertEqual(c.sizeof(GuestRequest), 0x48)
        self.assertEqual(GuestRequest.file.offset, 0x20)
        self.assertEqual(GuestRequest.source_size.offset, 0x30)
        packet = bytearray(record(1, 2))
        self.queue.enqueue_request(packet)
        packet[:] = bytes(len(packet))
        status = self.queue.enqueue_status()
        self.assertEqual(status.hresult, E_PENDING)
        self.assertEqual(self.buf, b"!" * 16)
        self.queue.submit()
        self.assertEqual(status.hresult, S_OK)
        self.assertEqual(self.buf, b"bc" + b"!" * 14)

    def test_zlib_exact_output(self):
        self.queue.enqueue_request(record(4, len(self.compressed), flags=1))
        status = self.queue.enqueue_status()
        self.queue.submit()
        self.assertEqual(status.hresult, S_OK)
        self.assertEqual(self.buf, b"1234567890123456")

    def test_positioned_reads_use_live_asset_handle(self):
        mount = AssetFiles(self.file.parent)
        handle = mount.open("D:\\fixture")
        def close_if_open():
            try:
                mount.close(handle)
            except InvalidAssetHandle:
                pass

        self.addCleanup(close_if_open)
        queue = StorageQueue({0x2000: mount.storage_source(handle)}, {0x1000: self.buf})
        self.assertEqual(mount.read(handle, 1), b"a")
        queue.enqueue_request(record(1, 2))
        complete = queue.enqueue_status()
        queue.submit()
        self.assertEqual(complete.hresult, S_OK)
        self.assertEqual(self.buf, b"bc" + b"!" * 14)
        self.assertEqual(mount.read(handle, 1), b"b")

        queue.enqueue_request(record(0, 4))
        closed = queue.enqueue_status()
        mount.close(handle)
        queue.submit()
        self.assertEqual(closed.hresult, E_INVALIDDATA)
        self.assertIn("handle was closed", closed.detail)
        self.assertEqual(self.buf, b"bc" + b"!" * 14)

    def test_parallel_queues_read_the_same_file_and_close_preserves_accepted_io(self):
        assets = AssetFiles(self.file.parent, max_handles=2)
        left, right = (assets.open(r"D:\fixture") for _ in range(2))
        self.addCleanup(assets.close, right)
        barrier = Barrier(3, timeout=5)
        resume = Event()
        buffers = [bytearray(2), bytearray(2)]
        queues = [StorageQueue({0x2000: assets.storage_source(handle)}, {0x1000: buffer})
                  for handle, buffer in zip((left, right), buffers)]
        markers = []
        for offset, queue in enumerate(queues):
            queue.enqueue_request(record(offset, 2, capacity=2))
            markers.append(queue.enqueue_status())

        def hold(stream, offset, size):
            barrier.wait()
            if not resume.wait(5):
                raise TimeoutError("Read test did not release both workers")
            return read_file_at(stream, offset, size)

        with patch("runtime.asset_files.read_file_at", side_effect=hold):
            with ThreadPoolExecutor(max_workers=2) as pool:
                work = [pool.submit(queue.submit) for queue in queues]
                try:
                    barrier.wait()
                    self.assertEqual([m.hresult for m in markers], [E_PENDING, E_PENDING])
                    assets.close(left)  # Removes the handle, but the worker still leases its stream.
                    self.assertEqual(assets.size(right), self.file.stat().st_size)
                    with self.assertRaises(OSError):
                        assets.open(r"D:\fixture")  # The closing stream still occupies the FD budget.
                finally:
                    resume.set()
                for item in work:
                    item.result(timeout=5)
        self.assertEqual([m.hresult for m in markers], [S_OK, S_OK])
        self.assertEqual(buffers, [b"ab", b"bc"])
        assets.close(assets.open(r"D:\fixture"))
        queues[0].enqueue_request(record(0, 2, capacity=2))
        stale = queues[0].enqueue_status()
        queues[0].submit()
        self.assertEqual(stale.hresult, E_INVALIDDATA)
        self.assertEqual(buffers[0], b"ab")

    @unittest.skipUnless(hasattr(os, "pread"), "POSIX pread required")
    def test_pread_overlaps_on_one_open_stream_without_advancing_guest_cursor(self):
        assets = AssetFiles(self.file.parent)
        handle = assets.open(r"D:\fixture")
        self.addCleanup(assets.close, handle)
        twin = assets.duplicate(handle)
        self.addCleanup(assets.close, twin)
        self.assertEqual(assets.read(handle, 1), b"a")
        sources = [assets.storage_source(handle), assets.storage_source(twin)]
        rendezvous = Barrier(2, timeout=5)
        descriptors = []

        def synchronise(stream, offset, size):
            descriptors.append(stream.fileno())
            rendezvous.wait()
            return read_file_at(stream, offset, size)

        with patch("runtime.asset_files.read_file_at", side_effect=synchronise):
            with ThreadPoolExecutor(max_workers=2) as pool:
                tasks = [pool.submit(source.read_at, offset, 2) for offset, source in enumerate(sources)]
                self.assertEqual([task.result(timeout=5) for task in tasks], [b"ab", b"bc"])
        self.assertEqual(len(set(descriptors)), 1)
        self.assertEqual((assets.read(handle, 1), assets.read(twin, 1)), (b"b", b"a"))

    def test_first_failure_and_marker_reset(self):
        self.queue.enqueue_request(record(4, len(self.compressed) - 1, flags=1))
        self.queue.submit()
        self.assertEqual(self.buf, b"!" * 16)
        self.queue.enqueue_request(record(0, 4, flags=1 << 21))
        previous = self.queue.enqueue_status()
        unsupported = self.queue.enqueue_status()
        self.queue.submit()
        self.assertEqual(previous.hresult, E_INVALIDDATA)
        self.assertTrue(previous.detail)
        self.assertEqual(unsupported.hresult, S_OK)
        self.assertEqual(self.buf, b"!" * 16)

    def test_unbound_and_unsupported_requests(self):
        self.queue.enqueue_request(record(0, 4, flags=1 << 21))
        flags = self.queue.enqueue_status()
        self.queue.enqueue_request(record(0, 4, target=42))
        target = self.queue.enqueue_status()
        self.queue.submit()
        self.assertEqual(flags.hresult, E_NOTIMPL)
        self.assertEqual(target.hresult, E_INVALIDARG)
        self.assertEqual(self.buf, b"!" * 16)

    def test_read_memory_pressure_completes_marker_and_allows_retry(self):
        self.queue.enqueue_request(record(0, 4))
        failed = self.queue.enqueue_status()
        with patch("runtime.scarlett_storage.read_request", side_effect=MemoryError("staging allocation")):
            self.queue.submit()
        self.assertEqual((failed.hresult, failed.detail), (E_OUTOFMEMORY, "staging allocation"))
        self.assertEqual(self.buf, b"!" * 16)
        self.queue.enqueue_request(record(0, 4))
        retry = self.queue.enqueue_status()
        self.queue.submit()
        self.assertEqual(retry.hresult, S_OK)
        self.assertEqual(self.buf[:4], b"abcd")

    def test_tag_cancellation_preserves_markers_and_ignores_later_enqueues(self):
        other = bytearray(b"....")
        self.queue.buffers[0x1008] = other
        self.queue.enqueue_request(record(0, 4, tag=0xab))
        first = self.queue.enqueue_status()
        self.queue.enqueue_request(record(0, 1, capacity=4, target=0x1008, tag=0xbb))
        with self.assertRaises(ValueError):
            self.queue.cancel_requests_with_tag(-1, 0xa0)
        self.queue.cancel_requests_with_tag(0xf0, 0xa0)
        self.queue.enqueue_request(record(1, 2, capacity=4, target=0x1008, tag=0xab))
        second = self.queue.enqueue_status()
        self.queue.submit()
        self.assertEqual((first.hresult, second.hresult), (S_OK, S_OK))
        self.assertEqual(self.buf, b"!" * 16)
        self.assertEqual(other, b"bc..")

    def test_capacity_and_malformed_record(self):
        queue = StorageQueue({}, {}, capacity=1)
        with self.assertRaises(ValueError):
            queue.enqueue_request(b"short")
        marker = queue.enqueue_status()
        with self.assertRaises(BufferError):
            queue.enqueue_status()
        self.assertEqual(marker.hresult, E_PENDING)
        queue.submit()
        self.assertEqual(marker.hresult, S_OK)

    def page_queue(self):
        pages = PageMemory()
        pages.map_page(7, ord("!"))
        pages.map_page(99, ord("?"))
        self.queue = StorageQueue({0x2000: self.file}, {}, pages=pages)
        return pages

    def test_binds_page_list_at_enqueue_and_scatters(self):
        pages = self.page_queue()
        pages.map_list(0x1000, [7, 99])
        self.queue.enqueue_request(record(4, len(self.compressed), flags=PAGE_DESTINATION | 1,
                                          page_offset=PAGE_SIZE - 2))
        marker = self.queue.enqueue_status()
        self.queue.submit()
        self.assertEqual(marker.hresult, S_OK)
        self.assertTrue(pages.read_page(7).endswith(b"!12"))
        self.assertTrue(pages.read_page(99).startswith(b"34567890123456?"))

    def test_missing_second_page_and_corruption_preserve_bytes(self):
        pages = self.page_queue()
        pages.map_list(0x1000, [7, 99])
        pages.unmap_page(99)
        self.queue.enqueue_request(record(0, 4, flags=PAGE_DESTINATION, page_offset=PAGE_SIZE - 2))
        absent = self.queue.enqueue_status()
        self.queue.submit()
        pages.map_page(99, ord("?"))
        self.queue.enqueue_request(record(4, len(self.compressed) - 1, flags=PAGE_DESTINATION | 1,
                                          page_offset=PAGE_SIZE - 2))
        corrupt = self.queue.enqueue_status()
        self.queue.submit()
        self.assertEqual((absent.hresult, corrupt.hresult), (E_INVALIDARG, E_INVALIDDATA))
        self.assertEqual(pages.read_page(7), b"!" * PAGE_SIZE)
        self.assertEqual(pages.read_page(99), b"?" * PAGE_SIZE)

    def test_remap_during_read_prevents_publishing(self):
        pages = self.page_queue()
        pages.map_list(0x1000, [7, 99])
        self.queue.enqueue_request(record(0, 4, flags=PAGE_DESTINATION, page_offset=PAGE_SIZE - 2))
        marker = self.queue.enqueue_status()

        def read_then_remap(*args):
            data = read_request(*args)
            pages.map_page(99, ord("+"))
            return data

        with patch("runtime.scarlett_storage.read_request", side_effect=read_then_remap):
            self.queue.submit()
        self.assertEqual(marker.hresult, E_INVALIDARG)
        self.assertEqual(pages.read_page(7), b"!" * PAGE_SIZE)
        self.assertEqual(pages.read_page(99), b"+" * PAGE_SIZE)


    def test_late_page_list_cannot_retarget_an_enqueued_request(self):
        pages = self.page_queue()
        self.queue.enqueue_request(record(0, 4, flags=PAGE_DESTINATION))
        marker = self.queue.enqueue_status()
        pages.map_list(0x1000, [7])
        self.queue.submit()
        self.assertEqual(marker.hresult, E_INVALIDARG)
        self.assertEqual(pages.read_page(7), b"!" * PAGE_SIZE)

    def test_replaced_source_or_flat_target_cannot_receive_queued_io(self):
        alternate = self.file.parent / "replacement"
        alternate.write_bytes(b"abcd")
        self.queue.enqueue_request(record(0, 4))
        marker = self.queue.enqueue_status()
        self.queue.sources[0x2000] = alternate
        self.queue.submit()
        self.assertEqual(marker.hresult, E_INVALIDARG)
        self.assertEqual(self.buf, b"!" * 16)

        self.queue.enqueue_request(record(0, 4))
        marker = self.queue.enqueue_status()
        replacement = bytearray(b"?" * 16)
        self.queue.buffers[0x1000] = replacement
        self.queue.submit()
        self.assertEqual(marker.hresult, E_INVALIDARG)
        self.assertEqual((self.buf, replacement), (b"!" * 16, b"?" * 16))
