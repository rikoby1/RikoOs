"""Build and run a Win64 client of the Scarlett D3D12 import surface."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from .check_application_media import compile_application
from .check_d3d12_application import windows_includes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", default="cl.exe" if sys.platform == "win32" else "x86_64-w64-mingw32-g++")
    parser.add_argument("--dlltool", default="x86_64-w64-mingw32-dlltool")
    parser.add_argument("--gpu", type=int, default=0)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="riko-scarlett-d3d12-") as directory:
        includes = windows_includes(args.compiler) if sys.platform == "win32" else ()
        exe = compile_application(Path(directory), args.compiler, args.dlltool,
                                  source_name="scarlett_application.cpp", definitions=("d3d12-xs.def",),
                                  include_dirs=includes, hosted_headers=True)
        launcher = ("runtime.launch", "run") if sys.platform == "linux" else ("runtime.application",)
        result = subprocess.run([sys.executable, "-m", *launcher, str(exe), "--trusted-test", "--d3d12",
                                 "--gpu", str(args.gpu)], capture_output=True, text=True, timeout=180)
        if result.returncode or "Validation Error" in result.stdout + result.stderr:
            raise RuntimeError(result.stdout + result.stderr)
        events = [json.loads(line) for line in result.stdout.splitlines()]
        if [item["version"] for item in events if item["event"] == "d3d12_root_serialized"] != [1, 2]:
            raise RuntimeError(result.stdout + result.stderr)
        if [item["abi"] for item in events if item["event"] == "d3d12_device_created"] != ["scarlett"]:
            raise RuntimeError(result.stdout + result.stderr)
        print(result.stdout, end="")


if __name__ == "__main__":
    main()
