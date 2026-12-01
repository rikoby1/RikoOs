"""Compile and launch the independent Win64 C++ startup package."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile


SOURCES = Path(__file__).resolve().parent.parent / "tests" / "win64"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", default="x86_64-w64-mingw32-g++")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        exe, dll, imports = (root / name for name in ("startup.exe", "riko_startup.dll", "libriko_startup.dll.a"))
        common = [args.compiler, "-O2", "-ffreestanding", "-fno-exceptions", "-fno-rtti", "-nostdlib"]
        subprocess.run([*common, "-shared", "-Wl,--entry,DllMain", f"-Wl,--out-implib,{imports}",
                        "-o", dll, SOURCES / "startup_library.cpp"], check=True)
        subprocess.run([*common, "-Wl,--entry,riko_entry", "-o", exe, SOURCES / "startup_application.cpp",
                        imports, "-lkernel32"], check=True)
        command = [sys.executable, "-m", "runtime.launch", "run", str(exe)]
        missing = subprocess.run([*command, "--preflight"], capture_output=True, text=True, timeout=180)
        events = [json.loads(line) for line in missing.stdout.splitlines()]
        if missing.returncode != 2 or not any(event.get("symbol") == "riko_score" for event in events):
            raise RuntimeError(missing.stdout + missing.stderr)
        subprocess.run([*command, "--dll", str(dll), "--trusted-test"], check=True, timeout=180)


if __name__ == "__main__":
    main()
