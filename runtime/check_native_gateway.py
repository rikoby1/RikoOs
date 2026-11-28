"""Compile and test the synthetic x64 gateway and DirectStorage round trip."""
import ctypes
from pathlib import Path
import platform
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib

from runtime.scarlett_storage import E_INVALIDDATA, E_PENDING, S_OK, StorageQueue

SOURCE = Path(__file__).with_name("native_gateway.rs")
BUILD = SOURCE.parent.parent / "build"
HOST = ctypes.CFUNCTYPE(ctypes.c_uint32, ctypes.c_uint32, *([ctypes.c_uint64] * 6))
ABI_ARGS = (0x123456789abcdef0, 2, 3, 4, 5, 0xfedcba9876543210)


class NativeGateway(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if platform.machine().lower() not in {"amd64", "x86_64"} or sys.platform not in {"linux", "win32"}:
            raise RuntimeError("The gateway fixture requires x86-64 Windows or Linux and rustc")
        BUILD.mkdir(exist_ok=True)
        library = BUILD / ("native_gateway.dll" if sys.platform == "win32" else "libnative_gateway.so")
        subprocess.run(["rustc", "--edition=2021", "--crate-type=cdylib", "-C", "opt-level=2",
                        "-o", library, SOURCE], check=True)
        cls.library = ctypes.CDLL(str(library))
        cls.library.riko_run_fixture.argtypes = [HOST]
        cls.library.riko_run_fixture.restype = ctypes.c_uint32

    def run_fixture(self, corrupt=False):
        expected = b"synthetic Scarlett storage"
        compressed = zlib.compress(expected)
        if corrupt:
            compressed = compressed[:-1]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "fixture.bin"
            path.write_bytes(b"skip" + compressed)
            region = bytearray(b"!" * len(expected))
            queue = StorageQueue({16: path}, {32: region})
            # Construct the guest request independently of the decoder format string.
            request = bytearray(0x48)
            struct.pack_into("<QQ", request, 0, 1, 32)
            struct.pack_into("<I", request, 0x18, len(region))
            struct.pack_into("<QQI", request, 0x20, 16, 4, len(compressed))
            events, markers, errors = [], [], []

            @HOST
            def dispatch(event, *args):
                events.append((event, args))
                # ctypes cannot propagate Python exceptions through this C callback.
                try:
                    if event == 0x18:
                        queue.enqueue_request(request)
                    elif event == 0x20:
                        marker = queue.enqueue_status()
                        self.assertEqual(marker.hresult, E_PENDING)
                        self.assertEqual(region, b"!" * len(expected))
                        markers.append(marker)
                    elif event == 0x30:
                        queue.submit()
                        return markers[0].hresult
                    elif event not in (1, 2, 3):
                        self.fail(f"Unexpected fixture operation {event:#x}")
                    return S_OK
                except Exception as exc:
                    errors.append(exc)
                    return 0x80004005

            result = self.library.riko_run_fixture(dispatch)
            if errors:
                raise errors[0]
            self.assertEqual([event for event, _ in events], [1, 2, 3, 0x18, 0x20, 0x30])
            self.assertEqual(events[0][1], (1, 0, 0, 0, 0, 0))
            self.assertEqual(events[1][1], events[0][1])
            self.assertEqual(events[2][1], ABI_ARGS)
            self.assertEqual(result, E_INVALIDDATA if corrupt else S_OK)
            self.assertEqual(region, b"!" * len(expected) if corrupt else expected)

    def test_guest_tls_and_storage(self):
        self.run_fixture()

    def test_corrupt_stream_reports_failure_without_writing(self):
        self.run_fixture(corrupt=True)


if __name__ == "__main__":
    unittest.main()
