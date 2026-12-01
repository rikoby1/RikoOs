"""Build an independent Win64 C++ program and exercise runtime storage and Vulkan."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from .check_compiled_application import SOURCES
from .pe_image import read_image


def compile_application(root, compiler, dlltool, *, source_name="media_application.cpp",
                        definitions=("riko-app.def",), include_dirs=(), defines=(), hosted_headers=False):
    source = SOURCES / source_name
    exe = root / source.with_suffix(".exe").name
    definitions = [SOURCES / name for name in definitions]
    libraries = []
    if sys.platform == "win32":
        toolchain = Path(shutil.which(compiler) or compiler).resolve().parent
        obj = root / source.with_suffix(".obj").name
        for definition in definitions:
            library = root / definition.with_suffix(".lib").name
            subprocess.run([toolchain / "lib.exe", "/nologo", "/machine:x64", f"/def:{definition}",
                            f"/out:{library}"], check=True)
            libraries.append(library)
        subprocess.run([compiler, "/nologo", "/c", "/O2", "/Zl", f"/Fo{obj}",
                        *(f"/I{path}" for path in include_dirs), *(f"/D{name}" for name in defines), source], check=True)
        subprocess.run([toolchain / "link.exe", "/nologo", "/entry:riko_entry", "/subsystem:console",
                        "/nodefaultlib", f"/out:{exe}", obj, *libraries], check=True)
    else:
        for definition in definitions:
            library = root / definition.with_suffix(".a").name
            subprocess.run([dlltool, "-m", "i386:x86-64", "-d", definition, "-l", library], check=True)
            libraries.append(library)
        obj = root / source.with_suffix(".o").name
        # MinGW Win32/D3D headers can require hosted libstdc++ declarations.
        # Compile those sources in the compiler's default hosted mode, then link without a CRT.
        language = ["-fno-builtin"] if hosted_headers else ["-ffreestanding"]
        subprocess.run([compiler, "-c", "-O2", *language, "-fno-exceptions", "-fno-rtti",
                        *(f"-I{path}" for path in include_dirs), *(f"-D{name}" for name in defines),
                        "-o", obj, source], check=True)
        subprocess.run([compiler, "-nostdlib", "-Wl,--entry,riko_entry", "-o", exe, obj, *libraries], check=True)
    image = read_image(exe)
    expected = {definition.read_text(encoding="ascii").splitlines()[0].split()[1].casefold()
                for definition in definitions}
    actual = {item.dll.casefold() for item in image.imports}
    if actual != expected or image.delay_imports:
        raise RuntimeError(f"Unexpected imports in {exe.name}. Expected {sorted(expected)}, got {sorted(actual)}")
    return exe


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", default="cl.exe" if sys.platform == "win32" else "x86_64-w64-mingw32-g++")
    parser.add_argument("--dlltool", default="x86_64-w64-mingw32-dlltool")
    parser.add_argument("--gpu", type=int, choices=range(32), default=0)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        exe = compile_application(root, args.compiler, args.dlltool)
        assets = root / "assets"
        assets.mkdir()
        picture = assets / "picture.bin"
        data = b"RIKO" + bytes(channel for y in range(32) for x in range(64)
                               for channel in (17 + x, 37 + y, 64 + (x ^ y), 255))
        picture.write_bytes(data)
        launcher = ["runtime.launch", "run"] if sys.platform == "linux" else ["runtime.application"]
        command = [sys.executable, "-m", *launcher, str(exe)]
        denied = subprocess.run([*command, "--preflight"], capture_output=True, text=True, timeout=120)
        blockers = [json.loads(line) for line in denied.stdout.splitlines()]
        if denied.returncode != 2 or not any(item.get("symbol") == "RikoAppCall"
                                              and item.get("reason") == "application_services_disabled"
                                              for item in blockers):
            raise RuntimeError(denied.stdout + denied.stderr)
        run = subprocess.run([*command, "--trusted-test", "--assets", str(assets), "--gpu", str(args.gpu)],
                             capture_output=True, text=True, timeout=180)
        if run.returncode:
            raise RuntimeError(run.stdout + run.stderr)
        events = [json.loads(line) for line in run.stdout.splitlines()]
        presented = [item for item in events if item["event"] == "application_presented"]
        if presented != [dict(event="application_presented", width=64, height=32, gpu=args.gpu,
                              validation_errors=0)] or picture.read_bytes() != data:
            raise RuntimeError(run.stdout + run.stderr)
        print(run.stdout, end="")


if __name__ == "__main__":
    main()
