"""Verify the public Win64 DirectStorage codec using a local Microsoft fixture."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from graphics.check import BUILD, build

from .check_application_media import compile_application
from .check_d3d12_application import windows_includes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--compiler", default="cl.exe" if sys.platform == "win32" else "x86_64-w64-mingw32-g++")
    parser.add_argument("--dlltool", default="x86_64-w64-mingw32-dlltool")
    args = parser.parse_args()
    source = args.source.resolve(strict=True)
    tools = build(directory=BUILD.with_name(BUILD.name + "-gdeflate"),
                  configure=(f"-DRIKO_DIRECTSTORAGE_SOURCE={source}",))
    fixture = tools.with_name("riko_gdeflate_fixture" + tools.suffix)
    library = tools.with_name("riko_gdeflate.dll" if os.name == "nt" else "libriko_gdeflate.so")
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        data = root / "fixture.bin"
        subprocess.run([fixture, data], check=True, timeout=30)
        (root / "gdeflate_payload.h").write_text(
            "static const unsigned char compressed[] = {" + ",".join(map(str, data.read_bytes())) + "};\n",
            encoding="ascii")
        includes = windows_includes(args.compiler) if sys.platform == "win32" else ()
        app = compile_application(root, args.compiler, args.dlltool, source_name="gdeflate_application.cpp",
                                  definitions=("dstorage.def",), include_dirs=(*includes, root))
        launcher = ["runtime.launch", "run"] if sys.platform == "linux" else ["runtime.application"]
        command = [sys.executable, "-m", *launcher, str(app), "--trusted-test", "--directstorage", "--assets", directory]
        result = subprocess.run(command, env={**os.environ, "RIKO_GDEFLATE_LIBRARY": str(library)},
                                capture_output=True, text=True, timeout=120)
        if result.returncode:
            raise RuntimeError(result.stdout + result.stderr)
        events = [json.loads(line) for line in result.stdout.splitlines()]
        if [event["decoded_bytes"] for event in events if event["event"] == "directstorage_gdeflate_decoded"] != [131585]:
            raise RuntimeError(result.stdout)
        print(result.stdout, end="")


if __name__ == "__main__":
    main()
