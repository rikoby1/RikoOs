"""Run the scalar lowering probes using the Vulkan renderer."""
import argparse
import json
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
from zipfile import ZipFile

from .check import BUILD, build, environment
from .fixture_shader import make_container
from .rdna2_scalar import probe_fragment
from .shader_container import extract_native_stages


BITWISE_WORDS = (0x8a008000, 0x8b00c100, 0x8c00c100, 0x8d008000, 0x8e00c100)


def compile_probe(folder, addend, texture_element=1, *, reverse_branch=False, wrong_signedness=False,
                  invert_last_bitwise=False):
    # The host supplies s2=2. Signed extraction of bit 31 produces -1.
    # Both extractions contribute to the value sampled by the fragment shader.
    words = (
        0xd5800000, 255 << 18, 0xbf810000, 0xbfa00002,
        0xba80f814, addend - 1, 0xb901f814, 0x80000201,
        0x9380ff00, 0x00040000,
        0xbe8503ff, 0x80000000, 0x9405ff05, 0x007f001f, 0x80000500,
        # Borrow when s0 is 1. Save the selected value, exercise shifts and mask.
        0x80868200, 0x85008000, 0x8f008100, 0x90008100, 0x87008300,
        # Propagate carry and borrow between the low and high words.
        0x800682c1, 0x82068000, 0x80878180, 0x82808006,
        0x92068082, 0x87000600,  # Mask s0 to the low two bits.
        # The default host SGPR has bit 1 set. Branch over the alternate output.
        0xbf0d8102, 0xbf840001 if reverse_branch else 0xbf850001, 0xbe800380,
        # Keep the pixel pattern only if all MIN/MAX choices and their SCC
        # are correct, including the strict comparison on equal inputs.
        0x838881c1 if wrong_signedness else 0x830881c1, 0x85098083, 0xbf06c108, 0x85098009,
        0x838882c1, 0x85090980, 0xbf068208, 0x85098009,
        0x8408c182, 0x85098009, 0xbf068208, 0x85098009,
        0x84888282, 0x85090980, 0xbf068208, 0x85098009, 0x87000900,
        *BITWISE_WORDS[:-1], 0x8e008000 if invert_last_bitwise else BITWISE_WORDS[-1],
        0x7e020200, 0x34000281, 0x36000083, 0xbf810000,
    )
    isa = struct.pack(f"<{len(words)}I", *words)
    source = folder / "probe.frag"
    stage, = extract_native_stages(make_container(isa))
    source.write_text(probe_fragment(stage.code, output="v0", texture_element=texture_element, input_sgprs=(2,)),
                      encoding="utf-8")
    module = folder / "scene.frag.spv"
    subprocess.run(["glslc", "--target-env=vulkan1.1", source, "-o", module], check=True)
    subprocess.run(["spirv-val", "--target-env", "vulkan1.1", module], check=True)
    shutil.copyfile(BUILD / "scene.vert.spv", folder / "scene.vert.spv")


def verify_amd_decoder(decoder, archive, folder):
    with ZipFile(archive) as specs:
        entry = specs.getinfo("amdgpu_isa_rdna2.xml")
        if not 0 < entry.file_size <= 16 << 20:
            raise ValueError("Invalid AMD RDNA2 XML size")
        xml = specs.extract(entry, folder)
    shader = folder / "decode.bin"
    words = (0x80000201, 0x830881c1, *BITWISE_WORDS, 0xbf810000)
    shader.write_bytes(struct.pack(f"<{len(words)}I", *words))
    result = subprocess.run([decoder, xml, shader], capture_output=True, text=True, timeout=30, check=True)
    actual = result.stdout.splitlines()
    scalar = ("S_ADD_U32", "S_MIN_I32", "S_ANDN2_B32", "S_ORN2_B32", "S_NAND_B32", "S_NOR_B32", "S_XNOR_B32")
    if actual != [*(f"{name}\tENC_SOP2" for name in scalar), "S_ENDPGM\tENC_SOPP"]:
        raise RuntimeError(f"AMD RDNA2 decoder disagrees with the known instruction stream: {actual}")
    shader.write_bytes(b"\x00")
    malformed = subprocess.run([decoder, xml, shader], capture_output=True, text=True, timeout=30)
    if malformed.returncode != 1 or malformed.stdout:
        raise RuntimeError("AMD RDNA2 wrapper accepted an incomplete instruction word")
    return len(actual)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--amd-isa-source", type=Path)
    parser.add_argument("--amd-isa-archive", type=Path)
    args = parser.parse_args()
    if bool(args.amd_isa_source) != bool(args.amd_isa_archive):
        parser.error("Specify both the local AMD decoder source and the official ISA ZIP")
    binary = build()
    with tempfile.TemporaryDirectory() as directory:
        folder = Path(directory)
        amd_decoded = None
        if args.amd_isa_source:
            source = args.amd_isa_source.resolve(strict=True)
            isa_build = BUILD.with_name(BUILD.name + "-amd-isa")
            isa_renderer = build(directory=isa_build, configure=(f"-DRIKO_AMD_ISA_SOURCE={source}",))
            decoder = isa_renderer.with_name("riko_rdna2_decode" + isa_renderer.suffix)
            amd_decoded = verify_amd_decoder(decoder, args.amd_isa_archive, folder)
        compile_probe(folder, 1)
        correct = subprocess.run([binary, folder, "on"], text=True, capture_output=True, timeout=120)
        fields = [line.split("\t") for line in correct.stdout.splitlines() if line.startswith("raster\t")]
        if correct.returncode or not fields or any(int(row[5]) for row in fields):
            raise RuntimeError(correct.stdout + correct.stderr)
        if "validation_errors\t0" not in correct.stdout.splitlines():
            raise RuntimeError("Missing clean Vulkan validation result")
        def verify_difference(addend, texture_element, **options):
            compile_probe(folder, addend, texture_element, **options)
            run = subprocess.run([binary, folder, "on", fields[0][1]],
                                 text=True, capture_output=True, timeout=60)
            raster = next((line.split("\t") for line in run.stdout.splitlines() if line.startswith("raster\t")), [])
            if run.returncode != 1 or "Raster output differs" not in run.stderr or not raster or not int(raster[5]):
                raise RuntimeError("Negative probe failed to change pixels: " + run.stderr)
            return {"device": raster[2], "different_pixels": int(raster[5])}

        changed_input = verify_difference(2, 1)
        changed_descriptor = verify_difference(1, 0)
        changed_branch = verify_difference(1, 1, reverse_branch=True)
        changed_signedness = verify_difference(1, 1, wrong_signedness=True)
        changed_bitwise = verify_difference(1, 1, invert_last_bitwise=True)
        if changed_descriptor["different_pixels"] != 3456:
            raise RuntimeError(f"Wrong descriptor affected unexpected pixels: {changed_descriptor}")
        print(json.dumps({
            "environment": environment(),
            "scope": "synthetic DXBC/XDAT to RDNA2 fragment with explicit SGPR input",
            "devices": [{"name": row[2], "checked_pixels": 12288, "different_pixels": int(row[5])}
                        for row in fields],
            "validation_errors": 0,
            "amd_decoded_instructions": amd_decoded,
            "changed_input": changed_input,
            "changed_descriptor": changed_descriptor,
            "changed_branch": changed_branch,
            "changed_signedness": changed_signedness,
            "changed_bitwise": changed_bitwise,
        }, ensure_ascii=True))


if __name__ == "__main__":
    main()
