"""Decode a bounded XDAT compute program and exercise it on the Vulkan hosts."""
import re
import struct
import subprocess
import tempfile
from pathlib import Path

from .check import ROOT, build
from .fixture_shader import make_container
from .rdna2_wave import COMPUTE_SHADER, ENDPGM, READLANE, decode_readlane
from .shader_container import extract_native_stages


def main():
    # A scalar read from the upper half even on a physical Wave32 device.
    lane = 47
    code = struct.pack("<III", READLANE | 4, 256 | ((128 + lane) << 9), ENDPGM)
    stage, = extract_native_stages(make_container(code, kind=COMPUTE_SHADER, wave_size=64))
    lower = decode_readlane(stage, local_size=(64, 1, 1), available_vgprs={0})
    if (lower.destination, lower.source, lower.lane) != (4, 0, lane):
        raise RuntimeError("Unexpected Wave64 decode")
    binary = build()
    with tempfile.TemporaryDirectory() as directory:
        folder = Path(directory)
        module = folder / "wave64_probe.comp.spv"
        subprocess.run(["glslc", "--target-env=vulkan1.1", f"-DRIKO_READLANE={lower.lane}u",
                        ROOT / "wave64_probe.comp", "-o", module], check=True)
        subprocess.run(["spirv-val", "--target-env", "vulkan1.1", module], check=True)
        run = subprocess.run([binary, folder, "on", "-1", "wave64", str(lane)],
                             text=True, capture_output=True, timeout=120)
        if (run.returncode or "validation_errors\t0" not in run.stdout.splitlines()
                or not re.search(r"(?m)^wave64\t\d+\t[^\n]+\t32\t2560$", run.stdout)):
            raise RuntimeError(run.stdout + run.stderr)
        print(run.stdout, end="")


if __name__ == "__main__":
    main()
