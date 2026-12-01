"""Build and run a separate D3D12 application using SDK interface declarations."""
import argparse
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile

from graphics.check import BUILD, build

from .check_application_media import compile_application
from .d3d12_shader import _tool
from .stream import StreamError
from .texture_upload import read_navi21_rgba8


def _write_detiled_fixture(source, directory):
    addrlib_build = BUILD.with_name(BUILD.name + "-texture-layout")
    renderer = build(directory=addrlib_build, configure=(f"-DRIKO_MESA_ADDRLIB_SOURCE={source}",))
    library = renderer.with_name("riko_texture_upload.dll" if sys.platform == "win32" else "libriko_texture_upload.so")
    test_file = directory / "surface.bin"
    tiled_size = 65536
    test_file.write_bytes(b"TILE" + b"".join(struct.pack("<I", i) for i in range(tiled_size // 4)))
    linear = read_navi21_rgba8(test_file, 4, tiled_size, 64, 19, library=library)
    words = tuple(value for value, in struct.iter_unpack("<I", linear))
    if len(set(words)) != 64 * 19 or words[0] != 0 or max(words) >= tiled_size // 4:
        raise RuntimeError("Addrlib did not produce a unique in-range address for each texel")
    try:
        read_navi21_rgba8(test_file, 4, tiled_size - 4, 64, 19, library=library)
    except StreamError:
        pass
    else:
        raise RuntimeError("Addrlib accepted a truncated tiled texture")
    (directory / "detiled_surface.h").write_text(
        "static const unsigned detiled_surface[]={" + ",".join(map(str, words)) + "};\n", encoding="ascii")


def windows_includes(compiler):
    installation = Path(shutil.which(compiler) or compiler).resolve().parents[3]
    root = Path(os.environ["ProgramFiles(x86)"]) / "Windows Kits" / "10" / "Include"
    versions = sorted((path for path in root.iterdir() if (path / "um" / "d3d12.h").is_file()), reverse=True)
    if not versions:
        raise RuntimeError("Windows SDK with d3d12.h is required")
    return [installation / "include", *(versions[0] / name for name in ("um", "shared", "ucrt", "winrt"))]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", default="cl.exe" if sys.platform == "win32" else "x86_64-w64-mingw32-g++")
    parser.add_argument("--dlltool", default="x86_64-w64-mingw32-dlltool")
    parser.add_argument("--gpu", type=int, choices=range(32), default=0)
    parser.add_argument("--present", action="store_true", help="Exercise the project bridge to Vulkan presentation")
    parser.add_argument("--root-tables", action="store_true", help="Exercise t0 and s0 root descriptor tables using DXC")
    parser.add_argument("--addrlib-source", type=Path, help="Read the upload fixture from a Mesa addrlib tiled asset")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        directory = Path(directory)
        includes = windows_includes(args.compiler) if sys.platform == "win32" else ()
        definitions = ("d3d12.def", "riko-app.def") if args.present else ("d3d12.def",)
        defines = ("RIKO_D3D12_PRESENT",) if args.present else ()
        if args.addrlib_source:
            _write_detiled_fixture(args.addrlib_source.resolve(strict=True), directory)
            defines += ("RIKO_DETILED_SURFACE",)
        if args.root_tables:
            hlsl = directory / "root.hlsl"
            binary = hlsl.with_suffix(".bin")
            hlsl.write_text('#define Root "RootConstants(num32BitConstants=16,b0),'
                            'DescriptorTable(SRV(t0),visibility=SHADER_VISIBILITY_PIXEL),'
                            'DescriptorTable(Sampler(s0),visibility=SHADER_VISIBILITY_PIXEL)"\n', encoding="ascii")
            subprocess.run([_tool("dxc"), "-T", "rootsig_1_0", "-E", "Root", "-Fo", binary, hlsl],
                           check=True, timeout=30)
            (directory / "descriptor_root.h").write_text(
                "static const unsigned char descriptor_root[]={" + ",".join(map(str, binary.read_bytes())) + "};\n",
                encoding="ascii")
            defines += ("RIKO_ROOT_TABLES",)
        exe = compile_application(directory, args.compiler, args.dlltool, source_name="d3d12_application.cpp",
                                  definitions=definitions, include_dirs=(*includes, directory), defines=defines,
                                  hosted_headers=True)
        launcher = ["runtime.launch", "run"] if sys.platform == "linux" else ["runtime.application"]
        run = subprocess.run([sys.executable, "-m", *launcher, str(exe), "--trusted-test", "--d3d12",
                              "--gpu", str(args.gpu)], capture_output=True, text=True, timeout=180)
        if run.returncode or "Validation Error" in run.stdout + run.stderr:
            raise RuntimeError(run.stdout + run.stderr)
        events = [json.loads(line) for line in run.stdout.splitlines()]
        if (not any(event["event"] == "d3d12_device_created" for event in events)
                or not any(event["event"] == "d3d12_queue_created" for event in events)
                or not any(event["event"] == "d3d12_buffer_created" and event["size"] == 16384 for event in events)
                or not any(event["event"] == "d3d12_submission_completed" and event["copies"] == 1
                           for event in events)
                or not any(event["event"] == "d3d12_submission_completed" and event["clears"] == 1
                           and event["texture_copies"] == 2 and event["texture_uploads"] == 1
                           for event in events)):
            raise RuntimeError(run.stdout + run.stderr)
        if [event["value"] for event in events if event["event"] == "d3d12_fence_queued"] != [7, 8, 11]:
            raise RuntimeError(run.stdout + run.stderr)
        if [event["count"] for event in events if event["event"] == "d3d12_descriptor_heaps_bound"] != [2, 0]:
            raise RuntimeError(run.stdout + run.stderr)
        if [event["kind"] for event in events if event["event"] == "d3d12_shader_descriptor_written"] != ["srv", "sampler"]:
            raise RuntimeError(run.stdout + run.stderr)
        if args.root_tables and [event["index"] for event in events if event["event"] == "d3d12_root_table_bound"] != [1, 2]:
            raise RuntimeError(run.stdout + run.stderr)
        if args.present and not any(event["event"] == "application_presented"
                                    and event["width"] == 64 and event["height"] == 19
                                    and event["validation_errors"] == 0 for event in events):
            raise RuntimeError(run.stdout + run.stderr)
        probe_dir = Path(directory) / "dxgi"
        probe_dir.mkdir()
        probe = compile_application(probe_dir, args.compiler, args.dlltool, source_name="d3d12_application.cpp",
                                    definitions=("dxgi.def",), include_dirs=includes, defines=("RIKO_DXGI_PROBE",),
                                    hosted_headers=True)
        preflight = subprocess.run([sys.executable, "-m", *launcher, str(probe), "--preflight", "--d3d12"],
                                   capture_output=True, text=True, timeout=90)
        blockers = [json.loads(line) for line in preflight.stdout.splitlines()]
        if preflight.returncode != 2 or not any(event["event"] == "unresolved_import"
                                                and event["symbol"] == "CreateDXGIFactory2"
                                                and event["reason"] == "dxgi_swapchain_unavailable"
                                                for event in blockers):
            raise RuntimeError(preflight.stdout + preflight.stderr)
        print(run.stdout, end="")
        print(preflight.stdout, end="")


if __name__ == "__main__":
    main()
