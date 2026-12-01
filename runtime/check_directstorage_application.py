"""Run a separately linked DirectStorage COM client through the general launcher."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from .check_application_media import compile_application
from .check_d3d12_application import windows_includes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", default="cl.exe" if sys.platform == "win32" else "x86_64-w64-mingw32-g++")
    parser.add_argument("--dlltool", default="x86_64-w64-mingw32-dlltool")
    parser.add_argument("--gpu", type=int, choices=range(32), help="Also test writes to a D3D12 upload buffer")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        assets = root / "assets"
        (assets / "nested").mkdir(parents=True)
        compressed = bytes.fromhex("789c0bf2f4f60fa2000300743e1351")
        payloads = {assets / "alpha.bin": b"abcdefg", assets / "nested" / "beta.bin": b"1234567",
                    assets / "compressed.bin": compressed, assets / "corrupt.bin": b"\0" + compressed[1:]}
        for path, data in payloads.items():
            path.write_bytes(data)
        includes = windows_includes(args.compiler) if sys.platform == "win32" else ()
        gpu = args.gpu is not None
        exe = compile_application(root, args.compiler, args.dlltool, source_name="directstorage_application.cpp",
                                  definitions=("xcrdapi.def", "d3d12.def") if gpu else ("xcrdapi.def",),
                                  include_dirs=includes, defines=("RIKO_STORAGE_GPU",) if gpu else (),
                                  hosted_headers=gpu)
        launcher = ["runtime.launch", "run"] if sys.platform == "linux" else ["runtime.application"]
        run = subprocess.run([sys.executable, "-m", *launcher, str(exe), "--trusted-test",
                              "--assets", str(assets), "--directstorage",
                              *(("--d3d12", "--gpu", str(args.gpu)) if gpu else ())],
                             capture_output=True, text=True, timeout=120)
        if run.returncode:
            raise RuntimeError(run.stdout + run.stderr)
        events = [json.loads(line) for line in run.stdout.splitlines()]
        if sum(event["event"] == "directstorage_submitted" and event["reads"] == event["markers"] == 1
               for event in events) != (7 if gpu else 5) or any(path.read_bytes() != data for path, data in payloads.items()):
            raise RuntimeError(run.stdout + run.stderr)
        if gpu and not any(event["event"] == "d3d12_submission_completed" and event["copies"] == 1 for event in events):
            raise RuntimeError(run.stdout + run.stderr)
        print(run.stdout, end="")


if __name__ == "__main__":
    main()
