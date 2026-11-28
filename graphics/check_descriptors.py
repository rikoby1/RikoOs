"""Compile an original D3D12 root signature with DXC and inspect its layout."""
from pathlib import Path
import subprocess
import tempfile

from .descriptor_layout import read_descriptor_tables

ROOT = ('#define RIKO_LAYOUT "DescriptorTable(SRV(t3,numDescriptors=2,space=4,offset=2),'
        'CBV(b0),visibility=SHADER_VISIBILITY_PIXEL),DescriptorTable(Sampler(s7,space=2))"\n')


def main():
    with tempfile.TemporaryDirectory() as directory:
        source = Path(directory) / "root.hlsl"
        output = Path(directory) / "root.bin"
        source.write_text(ROOT, encoding="ascii")
        for version in ("rootsig_1_0", "rootsig_1_1"):
            subprocess.run(["dxc", "-T", version, "-E", "RIKO_LAYOUT", source, "-Fo", output], check=True)
            layout = read_descriptor_tables(output.read_bytes())
            resources, samplers = layout.tables
            offsets = (resources.resolve("srv", 4, 4), resources.resolve("cbv", 0, 0),
                       samplers.resolve("sampler", 2, 7))
            if offsets != (3, 4, 0) or resources.visibility != 5:
                raise RuntimeError(f"Unexpected {version} layout: {layout}")
            print(f"{version}: resource offsets 3 and 4, sampler offset 0")


if __name__ == "__main__":
    main()
