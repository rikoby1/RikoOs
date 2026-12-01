"""Check fresh Linux GS/TLS slots across an EXE, a DLL and two managed workers."""
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from .fixture_pe import make_tls_worker_client, make_tls_worker_library
from .native_exports import GUEST_WORKER


def main():
    if sys.platform != "linux":
        raise SystemExit("The application static TLS check requires Linux AMD64")
    with TemporaryDirectory(prefix="riko-application-tls-") as directory:
        image = Path(directory) / "tls.exe"
        library = image.with_name("fixture.dll")
        image.write_bytes(make_tls_worker_client(GUEST_WORKER))
        library.write_bytes(make_tls_worker_library())
        return subprocess.run([sys.executable, "-m", "runtime.launch", "run", str(image),
                               "--dll", str(library), "--trusted-test"], timeout=120).returncode


if __name__ == "__main__":
    raise SystemExit(main())
