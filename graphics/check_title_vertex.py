"""Locally execute an eligible title vertex program with a known position oracle."""
import argparse
from pathlib import Path
import subprocess
import tempfile

from .check import build
from .rdna2_scalar import UnsupportedInstruction
from .rdna2_vertex import lower_vertex
from .shader_container import extract_native_stages
from .shader_pack import PREFIX_LIMIT, shader_records

FRAGMENT = """#version 450
layout(location=0) in vec4 parameter0;
layout(location=0) out vec4 color;
void main() {
    color = vec4(parameter0.x < 0.5 ? 1.0 : 0.0,
                 parameter0.y < 0.5 ? 1.0 : 0.0,
                 parameter0.z == 0.0 && parameter0.w == 1.0 ? 1.0 : 0.0, 1.0);
}
"""


def find_program(path):
    with path.open("rb") as archive:
        prefix = archive.read(PREFIX_LIMIT)
    for record in shader_records(prefix, 128):
        for stage in extract_native_stages(record):
            try:
                return lower_vertex(stage)
            except UnsupportedInstruction:
                continue
    raise RuntimeError("No complete compatible vertex entry in the bounded title sample")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--pipeline-library", action="store_true",
                        help="Create the Vulkan pipeline by linking separately compiled libraries")
    args = parser.parse_args()
    vertex = find_program(args.archive)
    renderer = build()
    with tempfile.TemporaryDirectory() as directory:
        folder = Path(directory)
        for suffix, source in (("vert", vertex), ("frag", FRAGMENT)):
            shader = folder / f"scene.{suffix}"
            module = shader.with_suffix(shader.suffix + ".spv")
            shader.write_text(source, encoding="utf-8")
            subprocess.run(["glslc", "--target-env=vulkan1.1", shader, "-o", module], check=True)
            subprocess.run(["spirv-val", "--target-env", "vulkan1.1", module], check=True)
        mode = "vertex-library" if args.pipeline_library else "vertex-params"
        subprocess.run([renderer, folder, "on", "-1", mode], check=True, timeout=120)


if __name__ == "__main__":
    main()
