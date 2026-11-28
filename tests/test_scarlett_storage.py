import ctypes as c
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zlib

from runtime.asset_files import AssetFiles, InvalidAssetHandle
from runtime.pages import PAGE_SIZE, PageMemory
from runtime.scarlett_storage import (
    E_INVALIDARG, E_INVALIDDATA, E_NOTIMPL, E_PENDING, PAGE_DESTINATION, S_OK, StorageQueue,
)
from runtime.stream import read_request


class GuestRequest(c.LittleEndianStructure):
    _fields_ = [
        ("options", c.c_uint64), ("destination", c.c_uint64),
        ("page_offset", c.c_uint64), ("destination_size", c.c_uint32),
        ("file", c.c_uint64), ("offset", c.c_uint64), ("source_size", c.c_uint32),
        ("intermediate", c.c_uint32), ("tag", c.c_uint64), ("name", c.c_uint64),
    ]


def record(offset, size, capacity=16, flags=0, target=0x1000, page_offset=0):
    return bytes(GuestRequest(flags, target, page_offset, capacity, 0x2000, offset, size, 0, 0, 0))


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
