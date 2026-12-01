"""Verify DLL notification opt-out through both public import names."""
from pathlib import Path
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory

from .fixture_pe import make_notification_client, make_thread_notification_library
from .native_exports import DISABLE_THREAD_LIBRARY_CALLS_SCOPED, GUEST_WORKER, MODULE_SYMBOLS


def main():
    launcher = ("runtime.launch", "run") if sys.platform == "linux" else ("runtime.application",)
    with TemporaryDirectory(prefix="riko-application-notify-") as directory:
        image = Path(directory) / "notify.exe"
        library = image.with_name("fixture.dll")
        dll = bytearray(make_thread_notification_library(static_tls=False))
        # Hash returns the DLL's thread-attach plus thread-detach counters.
        export = b"\x8b\x05" + struct.pack("<i", 0x2018 - 0x1066)
        export += b"\x03\x05" + struct.pack("<i", 0x201c - 0x106c) + b"\xc3"
        dll[0x260:0x260 + len(export)] = export
        library.write_bytes(dll)
        for api in (DISABLE_THREAD_LIBRARY_CALLS_SCOPED, ("kernel32.dll", "DisableThreadLibraryCalls")):
            image.write_bytes(make_notification_client(api, GUEST_WORKER, MODULE_SYMBOLS[0]))
            result = subprocess.run([sys.executable, "-m", *launcher, str(image), "--dll", str(library),
                                     "--trusted-test"], check=False, timeout=120)
            if result.returncode:
                return result.returncode
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
