"""Exercise a live Win64 RtlVirtualUnwind call through the application loader."""
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from .fixture_pe import make_virtual_unwind_fixture
from .native_exports import UNWIND_CAPTURE, UNWIND_VIRTUAL


def main():
    launcher = ("runtime.launch", "run") if sys.platform == "linux" else ("runtime.application",)
    with TemporaryDirectory(prefix="riko-application-unwind-") as directory:
        image = Path(directory) / "unwind.exe"
        image.write_bytes(make_virtual_unwind_fixture(UNWIND_VIRTUAL, UNWIND_CAPTURE, check_result=True))
        return subprocess.run([sys.executable, "-m", *launcher, str(image), "--trusted-test"],
                              check=False, timeout=120).returncode


if __name__ == "__main__":
    raise SystemExit(main())
