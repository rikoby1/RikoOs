"""Verify that worker registrations are drained by the application's _cexit."""
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from .fixture_pe import make_application_cexit_fixture
from .native_exports import CRT_PROCESS_EXIT, CRT_SCOPED_CEXIT, GUEST_WORKER


def main():
    launcher = ("runtime.launch", "run") if sys.platform == "linux" else ("runtime.application",)
    with TemporaryDirectory(prefix="riko-application-cexit-") as directory:
        image = Path(directory) / "cexit.exe"
        image.write_bytes(make_application_cexit_fixture((CRT_PROCESS_EXIT[0], CRT_SCOPED_CEXIT, GUEST_WORKER)))
        return subprocess.run([sys.executable, "-m", *launcher, str(image), "--trusted-test"],
                              timeout=120).returncode


if __name__ == "__main__":
    raise SystemExit(main())
