"""Compile and exercise a Win64 program using standard storage and Vulkan imports."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from .check_application_media import compile_application


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", default="cl.exe" if sys.platform == "win32" else "x86_64-w64-mingw32-g++")
    parser.add_argument("--dlltool", default="x86_64-w64-mingw32-dlltool")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        exe = compile_application(root, args.compiler, args.dlltool, source_name="standard_api_application.cpp",
                                  definitions=("kernel32-file.def", "vulkan-loader.def"))
        asset = root / "data.bin"
        payload = b"owned-RKO!"
        asset.write_bytes(payload)
        launcher = ["runtime.launch", "run"] if sys.platform == "linux" else ["runtime.application"]
        cmd = [sys.executable, "-m", *launcher, str(exe), "--assets", str(root), "--vulkan", "--trusted-test"]
        run = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        if run.returncode:
            raise RuntimeError(run.stdout + run.stderr)
        events = [json.loads(line) for line in run.stdout.splitlines()]
        if (not any(event["event"] == "vulkan_instance_created" for event in events)
                or not any(event["event"] == "vulkan_unavailable" and event["api"] == "vkCreateDevice"
                           for event in events)
                or asset.read_bytes() != payload):
            raise RuntimeError(run.stdout + run.stderr)
        print(run.stdout, end="")


if __name__ == "__main__":
    main()
