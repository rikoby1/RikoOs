"""Compile RDNA2 position exports through both Vulkan geometry paths."""
import argparse
from pathlib import Path
from shutil import copyfile
import struct
import subprocess
import tempfile

from .check import BUILD, ROOT, build
from .fixture_shader import make_container
from .rdna2_exports import EXP_TAG, POSITION0, candidate_exports, lower_position, position_expression
from .shader_container import extract_native_stages
from .shader_pack import PREFIX_LIMIT, shader_records


def read_probe_exports(path):
    selected = {}
    with path.open("rb") as stream:
        prefix = stream.read(PREFIX_LIMIT)
    for record in shader_records(prefix, 128):
        for stage in extract_native_stages(record):
            if stage.shader_kind not in (1, 13) or stage.shader_kind in selected:
                continue
            for item in candidate_exports(stage.code):
                if (item.target == POSITION0 and item.enable == 15 and item.done and not item.compressed
                        and not item.valid_mask and len(set(item.registers)) == 4):
                    selected[stage.shader_kind] = item
                    break
        if len(selected) == 2:
            return selected
    raise RuntimeError("No bounded archive candidate was found for both geometry stages")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, help="Probe expressions from a local read-only archive")
    args = parser.parse_args()
    archive = read_probe_exports(args.archive) if args.archive is not None else {}
    binary = build()
    with tempfile.TemporaryDirectory() as directory:
        folder = Path(directory)
        copyfile(BUILD / "scene.frag.spv", folder / "scene.frag.spv")
        for kind, suffix in ((1, "vert"), (13, "mesh")):
            # The two adapters supply original GPU probe attributes to explicit VGPRs.
            code = struct.pack("<III", EXP_TAG | (POSITION0 << 4) | 0x80f, 0x03020100, 0xbf810000)
            stage, = extract_native_stages(make_container(code, kind=kind, wave_size=64))
            index = "gl_VertexIndex" if kind == 1 else "lane"
            position = f"vec4(geometry.points[{index}].xy, 0.0, 1.0)"
            source = (ROOT / f"scene.{suffix}").read_text(encoding="utf-8")
            if kind in archive:
                item = archive[kind]
                inputs = {reg: f"floatBitsToUint(({position})[{i}])" for i, reg in enumerate(item.registers)}
                expression = lower_position(item, inputs)
            else:
                inputs = {i: f"floatBitsToUint(({position})[{i}])" for i in range(4)}
                expression = position_expression(stage, inputs)
            if source.count(position) != 1:
                raise RuntimeError("Unexpected reference position expression")
            local_shader = folder / f"scene.{suffix}"
            local_shader.write_text(source.replace(position, expression), encoding="utf-8")
            target = "vulkan1.1" if kind == 1 else "vulkan1.2"
            module = folder / f"scene.{suffix}.spv"
            subprocess.run(["glslc", f"--target-env={target}", local_shader, "-o", module], check=True)
            subprocess.run(["spirv-val", "--target-env", target, module], check=True)
            args = [binary, folder, "on", "-1"]
            if kind == 13:
                args.append("mesh")
            subprocess.run(args, check=True, timeout=120)


if __name__ == "__main__":
    main()
