"""Build an independent Windows SDK client and exercise the DXGI Vulkan swapchain."""
import argparse
import json
import subprocess
import struct
import sys
import tempfile
from pathlib import Path

from graphics.check_shader_reuse import SOURCE, STAGES, _fixture, _run
from graphics.build_bcpack import build_worker
from graphics.check import BUILD

from .check_application_media import compile_application
from .check_d3d12_application import windows_includes
from .d3d12_shader import _tool
from .stream import StreamError
from .texture_upload import read_bcpack_bc1_rgba8


def _compile_bcpack_fixture(source, directory):
    decoder = build_worker(source, BUILD.with_name(BUILD.name + "-bcpack"))
    # Owned 4x4 block encoded by the upstream encode_lanes API. All 12 lanes
    # have one symbol each. The two nonzero endpoint symbols are 30 and 62.
    encoded = bytes.fromhex(
        "1717171717171717030303030303030322220205040409049a9ab972c7c707c7"
        "0000ffff1d1d181da5a556b4111192111717171703030303222222229a9a9a9a00000000a5a5a5a5")
    asset = directory / "synthetic-bc1.bin"
    asset.write_bytes(b"BC1!" + encoded)
    linear = read_bcpack_bc1_rgba8(asset, 4, len(encoded), 4, 4, decoder=decoder)
    if linear != bytes((82, 83, 0, 255)) * 16:
        raise RuntimeError("BCPack returned different RGBA8 texels")
    try:
        read_bcpack_bc1_rgba8(asset, 4, 8, 4, 4, decoder=decoder)
    except StreamError:
        pass
    else:
        raise RuntimeError("The BCPack decoder accepted a truncated chunk")
    words = ",".join(hex(word) for word, in struct.iter_unpack("<I", linear))
    (directory / "bcpack_texture.h").write_text(f"static const unsigned decoded_bc1[] = {{{words}}};\n",
                                                encoding="ascii")


def _compile_dxil_header(directory, sampled):
    blobs, _ = _fixture()
    defines = ("-D", "RIKO_SAMPLE_DRAW") if sampled else ()
    if sampled:
        root = directory / "sampled.root"
        _run(_tool("dxc"), "-T", "rootsig_1_0", "-E", "SampleRoot", *defines, "-Fo", root, SOURCE)
        blobs["root"] = root.read_bytes()
    for prefix, _, entry, _ in STAGES:
        output = directory / f"{prefix}.dxil"
        _run(_tool("dxc"), "-T", f"{prefix}_6_0", "-E", entry, *defines, "-Fo", output, SOURCE)
        blobs[prefix] = output.read_bytes()
    with (directory / "d3d12_draw_dxil.h").open("w", encoding="ascii") as header:
        for symbol, blob in blobs.items():
            header.write(f"static constexpr unsigned char draw_{symbol}[] = {{\n")
            for start in range(0, len(blob), 16):
                header.write(", ".join(f"0x{value:02x}" for value in blob[start:start+16]) + ",\n")
            header.write("};\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", default="cl.exe" if sys.platform == "win32" else "x86_64-w64-mingw32-g++")
    parser.add_argument("--dlltool", default="x86_64-w64-mingw32-dlltool")
    parser.add_argument("--gpu", type=int, choices=range(32), default=0)
    parser.add_argument("--draw", action="store_true", help="Verify SDK shader drawing and pixel readback before Present")
    parser.add_argument("--dxil-spirv", type=Path, help="Compile and verify the SDK draw with upstream DXIL translation")
    parser.add_argument("--sampled", action="store_true", help="Upload and sample a texture through Win64 descriptor tables")
    parser.add_argument("--bcpack-source", type=Path, help="Use a BC1 BCPack chunk in the sampled draw")
    args = parser.parse_args()
    if args.dxil_spirv and not args.draw:
        parser.error("--dxil-spirv requires --draw")
    if args.sampled and not args.dxil_spirv:
        parser.error("--sampled requires --dxil-spirv and --draw")
    if args.bcpack_source and not args.sampled:
        parser.error("--bcpack-source requires --sampled")
    with tempfile.TemporaryDirectory() as directory:
        directory = Path(directory)
        includes = windows_includes(args.compiler) if sys.platform == "win32" else ()
        definitions = ("d3d12.def", "dxgi.def", "user32-window.def")
        flags = ()
        if args.draw:
            definitions += ("kernel32-event.def",)
            flags += ("RIKO_D3D12_DRAW",)
        translator = []
        if args.dxil_spirv:
            _compile_dxil_header(directory, args.sampled)
            flags += ("RIKO_D3D12_DXIL",)
            includes = (*includes, directory)
            translator = ["--dxil-spirv", str(args.dxil_spirv.resolve(strict=True))]
        if args.sampled:
            flags += ("RIKO_D3D12_SAMPLED",)
        if args.bcpack_source:
            _compile_bcpack_fixture(args.bcpack_source, directory)
            flags += ("RIKO_D3D12_BCPACK",)
        binary = compile_application(directory, args.compiler, args.dlltool, source_name="dxgi_application.cpp",
                                     definitions=definitions,
                                     include_dirs=includes, defines=flags, hosted_headers=True)
        launcher = ["runtime.launch", "run"] if sys.platform == "linux" else ["runtime.application"]
        run = subprocess.run([sys.executable, "-m", *launcher, str(binary), "--trusted-test", "--d3d12",
                              "--dxgi", "--gpu", str(args.gpu), *translator], capture_output=True, text=True, timeout=180)
        if run.returncode:
            raise RuntimeError(run.stdout + run.stderr)
        if "Validation Error" in run.stdout + run.stderr:
            raise RuntimeError(run.stdout + run.stderr)
        events = [json.loads(line) for line in run.stdout.splitlines()]
        frames = [(event["index"], event["count"]) for event in events if event["event"] == "dxgi_presented"]
        if frames != [(0, 1), (1, 2)]:
            raise RuntimeError(run.stdout + run.stderr)
        shader = "dxil" if args.dxil_spirv else "dxbc-sm5"
        if args.draw and (not any(event["event"] == "d3d12_pipeline_created" and event["shader"] == shader
                                  and event["sampled"] == args.sampled
                                  for event in events)
                          or [event["value"] for event in events if event["event"] == "d3d12_fence_queued"] != [1, 2]
                          or sum(event["event"] == "d3d12_submission_completed" and event["draws"] == 1
                                 and event["texture_copies"] == 1 for event in events) != 2):
            raise RuntimeError(run.stdout + run.stderr)
        if args.sampled and (sum(event.get("texture_uploads", 0) for event in events) != 1
                             or [event["index"] for event in events
                                 if event["event"] == "d3d12_root_table_bound"] != [1, 2, 1, 2]):
            raise RuntimeError(run.stdout + run.stderr)
        print(run.stdout, end="")


if __name__ == "__main__":
    main()
