"""Verify explicit process-level filter dispatch through both Win32 imports."""
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from .fixture_pe import make_unhandled_filter_fixture
from .native_exports import EXCEPTION_STARTUP_SYMBOLS, UNHANDLED_FILTER_SCOPED, WIN32_SYMBOLS


def main():
    launcher = ("runtime.launch", "run") if sys.platform == "linux" else ("runtime.application",)
    with TemporaryDirectory(prefix="riko-application-filter-") as directory:
        image = Path(directory) / "filter.exe"
        for api in (UNHANDLED_FILTER_SCOPED, ("kernel32.dll", "UnhandledExceptionFilter")):
            imports = (EXCEPTION_STARTUP_SYMBOLS[1], WIN32_SYMBOLS[2], WIN32_SYMBOLS[3], api)
            image.write_bytes(make_unhandled_filter_fixture(imports, check_result=True))
            result = subprocess.run([sys.executable, "-m", *launcher, str(image), "--trusted-test"],
                                    timeout=120)
            if result.returncode:
                return result.returncode
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
