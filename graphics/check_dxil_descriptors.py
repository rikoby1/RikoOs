"""Compare a directly linked dxil-spirv pixel shader with the Vulkan reference scene."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from runtime.d3d12_shader import _tool

from .check import BUILD, ROOT, build, environment


def _run(*args, env=None):
    process = subprocess.run(args, env=env, capture_output=True, text=True, timeout=60)
    if process.returncode:
        raise RuntimeError(process.stderr or process.stdout)
    return process.stdout


def _draw(renderer, data, gpu, mode):
    output = _run(renderer, data, "on", str(gpu), mode)
    frames = [line.split("\t") for line in output.splitlines() if line.startswith("raster\t")]
    if len(frames) != 1 or int(frames[0][5]) or "validation_errors\t0" not in output.splitlines():
        raise RuntimeError(f"Descriptor draw or validation failed: {output}")
    return frames[0][2]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dxil-source", required=True, type=Path)
    parser.add_argument("--dxil-library", required=True, type=Path)
    parser.add_argument("--gpu", type=int, choices=range(32), default=0)
    args = parser.parse_args()
    source = args.dxil_source.resolve(strict=True)
    library = args.dxil_library.resolve(strict=True)
    directory = BUILD.with_name(BUILD.name + "-dxil-descriptor")
    renderer = build(directory=directory, stdout=sys.stderr, configure=(
        f"-DRIKO_DXIL_INCLUDE_DIR={source}", f"-DRIKO_DXIL_LIBRARY={library}"))
    translator = renderer.with_name("riko_dxil_descriptor" + renderer.suffix)
    env = os.environ.copy()
    if os.name == "nt":
        env["PATH"] = str(library.parent) + os.pathsep + env.get("PATH", "")
    shader = ROOT / "scene_descriptor.hlsl"
    with tempfile.TemporaryDirectory() as folder:
        data = Path(folder)
        shutil.copyfile(directory / "scene.vert.spv", data / "scene.vert.spv")
        bytecode = data / "scene.dxil"
        spirv = data / "scene.frag.spv"
        _run(_tool("dxc"), "-T", "ps_6_0", "-E", "pixel", "-Fo", bytecode, shader)
        _run(translator, bytecode, spirv, env=env)
        _run(_tool("spirv-val"), "--target-env", "vulkan1.3", spirv)
        reference = _draw(renderer, directory, args.gpu, "raster")
        if _draw(renderer, data, args.gpu, "dxil-descriptors") != reference:
            raise RuntimeError("Descriptor tests used different Vulkan devices")
        invalid = data / "wrong_sampler.hlsl"
        invalid.write_text(shader.read_text(encoding="ascii").replace("register(s0, space1)",
                                                                         "register(s0, space0)"), encoding="ascii")
        _run(_tool("dxc"), "-T", "ps_6_0", "-E", "pixel", "-Fo", bytecode, invalid)
        rejected = data / "rejected.spv"
        result = subprocess.run([translator, bytecode, rejected], env=env, capture_output=True, text=True, timeout=30)
        if result.returncode != 1 or rejected.exists() or "Unsupported DXIL descriptor" not in result.stderr:
            raise RuntimeError(f"Unexpected result for a sampler in the wrong register space: {result.stderr}")
    print(json.dumps(dict(environment=environment(), device=reference, pixels_per_draw=128 * 96,
                          mismatched_pixels=0, validation_errors=0, wrong_sampler_space_rejected=True)))


if __name__ == "__main__":
    main()
