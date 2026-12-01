"""Compare independent shader outputs on the existing headless Vulkan path."""
import argparse
from contextlib import ExitStack
import ctypes as C
import hashlib
import json
from pathlib import Path
import re
from statistics import median
import struct
import subprocess
import tempfile
from time import perf_counter_ns

from runtime.d3d12_session import VulkanBackend, VulkanCommand, VulkanFailure
from runtime.d3d12_shader import ShaderUnsupported, _chunks, _tool, compile_stage, root_constants, validate_root_module

from .check import environment


SOURCE = Path(__file__).resolve().parents[1] / "tests" / "win64" / "d3d12_draw.hlsl"
WIDTH = HEIGHT = 64
ROW_BYTES = WIDTH * 4
PIXEL_BYTES = ROW_BYTES * HEIGHT
STAGES = (("vs", "vert", "vertex", 0), ("ps", "frag", "pixel", 4))


def _run(*command):
    result = subprocess.run(command, capture_output=True, text=True, timeout=30)
    if result.returncode:
        raise RuntimeError((result.stderr or result.stdout).strip()[:2000] or f"{command[0]} failed")


def _fixture():
    raw = SOURCE.with_name("d3d12_draw_bytecode.h").read_text(encoding="ascii")
    blobs = {key: bytes(int(value, 16) for value in re.findall(r"0x([0-9a-f]{2})", content))
             for key, content in re.findall(r"draw_(vs|ps|root)\[\]\s*=\s*\{([^}]+)\}", raw)}
    return blobs, root_constants(blobs["root"])


def _reject_dxil_descriptor(directory, dwords, converter):
    source = directory / "descriptor.hlsl"
    original = SOURCE.read_text(encoding="ascii")
    source.write_text(original.replace("float4 pixel()", "Texture2D<float4> extra : register(t0);\nfloat4 pixel()")
                      .replace("return values[3];", "return values[3] + extra.Load(int3(0, 0, 0));"), encoding="ascii")
    dxil = source.with_suffix(".dxil")
    _run(_tool("dxc"), "-T", "ps_6_0", "-E", "pixel", "-Fo", dxil, source)
    try:
        compile_stage(dxil.read_bytes(), "frag", dwords, dxil_spirv=converter)
    except ShaderUnsupported as error:
        if "without descriptor sets" in str(error):
            return
        raise
    raise ValueError("DXIL with a descriptor unexpectedly passed the D3D12 root profile")


def _prepare(directory, translated, export, dxil_converter, dxbc_converter):
    blobs, dwords = _fixture()
    paths = {"builtin_dxbc": [], "dxc_hlsl_reference": []}
    if translated:
        paths.update(supplied_dxbc=[], supplied_dxil=[])
    if dxil_converter:
        paths["upstream_dxil"] = []
    if export:
        export.mkdir()
    elapsed, dxil_hashes, candidates = {}, {}, {}
    for prefix, stage, entry, model in STAGES:
        start = perf_counter_ns()
        code, _, _ = compile_stage(blobs[prefix], stage, dwords)
        elapsed[f"builtin_dxbc_{prefix}_ms"] = (perf_counter_ns() - start) / 1e6
        paths["builtin_dxbc"].append(code)
        dxil = directory / f"{prefix}.dxil"
        reference = directory / f"dxc_{prefix}.spv"
        command = (_tool("dxc"), "-T", f"{prefix}_6_0", "-E", entry)
        _run(*command, "-Fo", dxil, SOURCE)
        native = dxil.read_bytes()
        if b"DXIL" not in _chunks(native):
            raise ValueError("DXC did not produce a DXIL container")
        dxil_hashes[prefix] = hashlib.sha256(native).hexdigest()
        if export:
            (export / f"{prefix}.dxil").write_bytes(native)
            (export / f"{prefix}.dxbc").write_bytes(blobs[prefix])
        if dxil_converter:
            start = perf_counter_ns()
            compiled, _, _ = compile_stage(native, stage, dwords, dxil_spirv=dxil_converter)
            elapsed[f"upstream_dxil_{prefix}_ms"] = (perf_counter_ns() - start) / 1e6
            paths["upstream_dxil"].append(compiled)
        if dxbc_converter:
            dxbc = directory / f"{prefix}.dxbc"
            raw = directory / f"upstream_dxbc_{prefix}.spv"
            dxbc.write_bytes(blobs[prefix])
            start = perf_counter_ns()
            _run(dxbc_converter, dxbc, "--spv", raw)
            elapsed[f"upstream_dxbc_{prefix}_ms"] = (perf_counter_ns() - start) / 1e6
            _run(_tool("spirv-val"), "--target-env", "vulkan1.3", raw)
            try:
                validate_root_module(raw.read_bytes(), model, raw)
            except (RuntimeError, ValueError) as error:
                candidates[f"upstream_dxbc_{prefix}"] = {"root_profile_accepted": False, "reason": str(error)}
            else:
                candidates[f"upstream_dxbc_{prefix}"] = {"root_profile_accepted": True}
        start = perf_counter_ns()
        _run(*command, "-spirv", "-fspv-target-env=vulkan1.0", "-fspv-entrypoint-name=main",
             *(("-fvk-invert-y",) if prefix == "vs" else ()), "-Fo", reference, SOURCE)
        elapsed[f"dxc_hlsl_reference_{prefix}_ms"] = (perf_counter_ns() - start) / 1e6
        paths["dxc_hlsl_reference"].append(reference.read_bytes())
        if translated:
            for kind in ("dxbc", "dxil"):
                module = translated / f"{kind}_{prefix}.spv"
                if not 20 <= module.stat().st_size <= (1 << 20):
                    raise ValueError(f"Unexpected module size for {module.name}")
                paths[f"supplied_{kind}"].append(module.read_bytes())
        for name, modules in paths.items():
            validate_root_module(modules[-1], model, directory / f"validate_{name}_{prefix}.spv")
    if dxbc_converter and all(item["root_profile_accepted"] for item in candidates.values()):
        paths["upstream_dxbc"] = [(directory / f"upstream_dxbc_{prefix}.spv").read_bytes()
                                 for prefix, _, _, _ in STAGES]
    if dxil_converter:
        _reject_dxil_descriptor(directory, dwords, dxil_converter)
        candidates["upstream_dxil_descriptor"] = {"root_profile_accepted": False, "expected": True}
    return paths, dwords, elapsed, dxil_hashes, candidates


def _render(backend, device, modules, dwords, runs):
    with ExitStack() as resources:
        start = perf_counter_ns()
        pipeline = backend.checked(backend.pipeline_create, device, modules[0], len(modules[0]),
                                   modules[1], len(modules[1]), dwords)
        create_ms = (perf_counter_ns() - start) / 1e6
        resources.callback(backend.pipeline_destroy, pipeline)
        usage = C.c_uint64()
        target = backend.checked(backend.image_create, device, WIDTH, HEIGHT, 16 << 20, C.byref(usage))
        resources.callback(backend.image_destroy, target)
        readback = backend.checked(backend.buffer_create, device, PIXEL_BYTES, 16 << 20, C.byref(usage))
        resources.callback(backend.buffer_destroy, readback)
        samples, images = [], []
        scene = (-.75, -.75, .5, 1., .75, -.75, .5, 1., 0., .75, .5, 1.)
        for frame in range(runs + 2):
            paint = (1., 0., 1., 1.) if frame % 2 else (0., 1., 0., 1.)
            words = struct.unpack("<16I", struct.pack("<16f", *scene, *paint))
            draw = VulkanCommand(4, target, 0, pipeline, 0, 3,
                                 viewport=(C.c_float * 6)(0, 0, WIDTH, HEIGHT, 0, 1),
                                 scissor=(C.c_int32 * 4)(0, 0, WIDTH, HEIGHT),
                                 constants=(C.c_uint32 * 32)(*words))
            commands = [VulkanCommand(1, target)] if frame == 0 else []
            commands.extend((VulkanCommand(2, target, color=(C.c_float * 4)(0, 0, 0, 1)), draw,
                             VulkanCommand(3, readback, 0, target, 0, ROW_BYTES)))
            start = perf_counter_ns()
            result = backend.submit_commands(device, (VulkanCommand * len(commands))(*commands), len(commands))
            if result:
                raise VulkanFailure(result)
            if frame >= 2:
                samples.append((perf_counter_ns() - start) / 1e6)
            if frame < 2:
                address = backend.checked(backend.buffer_map, readback)
                try:
                    images.append(C.string_at(address, PIXEL_BYTES))
                finally:
                    backend.buffer_unmap(readback)
    expected = ((0, 255, 0, 255), (255, 0, 255, 255))
    background = bytes((0, 0, 0, 255))
    for image, color in zip(images, expected):
        colors = set(struct.iter_unpack("<4B", image))
        if colors != {tuple(background), color} or image[:4] != background:
            raise ValueError("Root constants did not produce the expected foreground and background")
    return images, {"pipeline_create_ms": create_ms, "submit_and_wait_median_ms": median(samples),
                    "samples": len(samples), "rgba_sha256": [hashlib.sha256(frame).hexdigest() for frame in images]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gpu", type=int, choices=range(32), default=0)
    parser.add_argument("--runs", type=int, choices=range(3, 65), default=12)
    parser.add_argument("--translated-dir", type=Path,
                        help="Trusted local dxbc_vs/ps.spv and dxil_vs/ps.spv outputs with the root profile")
    parser.add_argument("--export-bytecode", type=Path, help="Write original DXBC and DXIL fixtures to a new directory")
    parser.add_argument("--dxil-spirv", type=Path, help="Path to a trusted upstream dxil-spirv executable")
    parser.add_argument("--dxbc-compiler", type=Path, help="Probe a trusted upstream dxbc_compiler executable")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        variants, dwords, conversion, dxil_hashes, candidates = _prepare(
            Path(directory), args.translated_dir, args.export_bytecode,
            args.dxil_spirv and args.dxil_spirv.resolve(), args.dxbc_compiler and args.dxbc_compiler.resolve())
        backend = VulkanBackend()
        device = backend.checked(backend.device_create, args.gpu, 0)
        try:
            baseline, results = None, {}
            for name, modules in variants.items():
                frames, metrics = _render(backend, device, modules, dwords, args.runs)
                if baseline is None:
                    baseline = frames
                elif baseline != frames:
                    raise ValueError(f"{name} differs from the baseline RGBA readback")
                results[name] = metrics
        finally:
            backend.device_destroy(device)
    print(json.dumps(dict(environment=environment(), gpu=args.gpu, root_dwords=dwords,
                          descriptor_sets=0, baseline_matches=True, shader_tool_ms=conversion,
                          fixture_dxil_sha256=dxil_hashes, candidates=candidates, results=results), indent=2))


if __name__ == "__main__":
    main()
