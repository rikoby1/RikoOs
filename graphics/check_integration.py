"""Exercise the native storage gateway, RDNA2 lowering and a Vulkan indirect draw."""
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile

from runtime.check_native_gateway import NativeGateway

from .check import BUILD, ROOT, build
from .fixture_shader import make_container
from .rdna2_scalar import probe_fragment
from .rdna2_wave import COMPUTE_SHADER, ENDPGM, READLANE, lower_indirect_gate
from .shader_container import extract_native_stages


DRAW = struct.Struct("<4I")
WORD = struct.Struct("<I")
HAS_COMPUTE = 0x100


def read_scene(native, vertices, *, overflow=True, first_vertex=0, second=False,
               wrong_multiplier=False, gate_lanes=None):
    # The sampler needs a period of 2. Each SCC decision can reduce it to 1.
    shader_words = (
        0x810181ff, 0x7fffffff if overflow else 0x7ffffffe,
        0x85008182,                     # Signed add overflow selects 2.
        0x81818101, 0x85008100,         # INT_MIN - 1 must also overflow.
        0xbf06ff01, 0x7fffffff, 0x85008100,  # The wrapped subtraction result.
        0x810282c1, 0x85000081,         # -1 + 2 crosses sign without overflow.
        0x81838182, 0x85000081,         # 2 - 1 must not overflow.
        0xbf810000,
    )
    programs = [(vertices, first_vertex, shader_words)]
    if second:
        # -1 * -2 wraps to 2. SCC starts clear and must remain clear.
        multiply = 0x9301c1c1 if wrong_multiplier else 0x9301c2c1
        programs.append((3, 0, (0xbf008180, multiply, 0x85000181, 0xbf810000)))
    payload = bytearray(WORD.pack(len(programs) | (HAS_COMPUTE if gate_lanes is not None else 0)))
    for count, first, words in programs:
        container = make_container(struct.pack(f"<{len(words)}I", *words))
        payload += DRAW.pack(count, 1, first, 0) + WORD.pack(len(container)) + container
    if gate_lanes is not None:
        high, low = gate_lanes
        code = struct.pack("<5I", READLANE | 4, 256 | ((128 + high) << 9),
                           READLANE | 5, 257 | ((128 + low) << 9), ENDPGM)
        container = make_container(code, kind=COMPUTE_SHADER, wave_size=64)
        payload += WORD.pack(len(container)) + container
    return native.run_fixture(expected=bytes(payload), cancel_decoy=True)


def install_scene(folder, payload, *, wrong_material=False):
    if len(payload) < WORD.size:
        raise ValueError("Missing storage-backed scene header")
    header, = WORD.unpack_from(payload)
    count = header & ~HAS_COMPUTE
    if count not in (1, 2):
        raise ValueError("Expected one or two storage-backed draws")
    packets = bytearray()
    programs = []
    cursor = WORD.size
    def take_stage():
        nonlocal cursor
        if len(payload) - cursor < WORD.size:
            raise ValueError("Missing storage-backed shader size")
        size, = WORD.unpack_from(payload, cursor)
        cursor += WORD.size
        if size > len(payload) - cursor:
            raise ValueError("Truncated storage-backed shader container")
        stage, = extract_native_stages(payload[cursor:cursor + size])
        cursor += size
        return stage

    for _ in range(count):
        if len(payload) - cursor < DRAW.size:
            raise ValueError("Truncated storage-backed draw header")
        packets += payload[cursor:cursor + DRAW.size]
        cursor += DRAW.size
        stage = take_stage()
        if stage.shader_kind != 0:
            raise ValueError("Expected a synthetic pixel stage")
        programs.append(stage.code)
    compute = take_stage() if header & HAS_COMPUTE else None
    if cursor != len(payload):
        raise ValueError("Trailing bytes after the scene")
    for index, code in enumerate(programs):
        stem = "scene" if index == 0 else "scene.second"
        source = folder / f"{stem}.frag"
        source.write_text(probe_fragment(code, texture_element=0 if index and wrong_material else 1),
                          encoding="utf-8")
        module = folder / f"{stem}.frag.spv"
        subprocess.run(["glslc", "--target-env=vulkan1.1", source, "-o", module], check=True)
        subprocess.run(["spirv-val", "--target-env", "vulkan1.1", module], check=True)
    if compute is not None:
        source = folder / "scene.indirect.comp"
        source.write_text(lower_indirect_gate(compute), encoding="utf-8")
        module = source.with_suffix(".comp.spv")
        subprocess.run(["glslc", "--target-env=vulkan1.1", f"-I{ROOT}", source, "-o", module], check=True)
        subprocess.run(["spirv-val", "--target-env", "vulkan1.1", module], check=True)
    (folder / "draw.bin").write_bytes(packets)


def raster_records(output):
    return [line.split("\t") for line in output.splitlines() if line.startswith("raster\t")]


def main():
    NativeGateway.setUpClass()
    native = NativeGateway()
    renderer = build()

    with tempfile.TemporaryDirectory() as directory:
        folder = Path(directory)
        shutil.copyfile(BUILD / "scene.vert.spv", folder / "scene.vert.spv")

        def render(*, gpu="-1", mode="indirect"):
            return subprocess.run([renderer, folder, "on", gpu, mode], capture_output=True,
                                  text=True, timeout=60)

        install_scene(folder, read_scene(native, 3))
        run = render()
        records = raster_records(run.stdout)
        if run.returncode or not records or any(int(row[5]) for row in records):
            raise RuntimeError(run.stdout + run.stderr)
        if "validation_errors\t0" not in run.stdout.splitlines():
            raise RuntimeError("Clean Vulkan validation result missing")
        print(run.stdout, end="")

        selected = records[0][1]
        install_scene(folder, read_scene(native, 3, second=True))
        split = render()
        split_rows = raster_records(split.stdout)
        if (split.returncode or len(split_rows) != len(records) or any(int(row[5]) for row in split_rows)
                or "validation_errors\t0" not in split.stdout.splitlines()):
            raise RuntimeError(split.stdout + split.stderr)
        print("two storage-backed pipelines and descriptor sets verified")

        install_scene(folder, read_scene(native, 3, second=True, gate_lanes=(47, 15)))
        gated = render(mode="indirect-compute")
        rows = raster_records(gated.stdout)
        if (gated.returncode or len(rows) != len(records) or any(int(row[5]) for row in rows)
                or "validation_errors\t0" not in gated.stdout.splitlines()):
            raise RuntimeError(gated.stdout + gated.stderr)
        print("storage-backed Wave64 compute writes both indirect draws, zero pixel differences on both devices")

        gate_device = next((row for row in records if int(row[3]) == 0x10de), records[0])
        for lanes in ((15, 15), (47, 47)):
            install_scene(folder, read_scene(native, 3, second=True, gate_lanes=lanes))
            masked = render(gpu=gate_device[1], mode="indirect-compute")
            rows = raster_records(masked.stdout)
            if (masked.returncode != 1 or len(rows) != 1 or int(rows[0][5]) != 3456
                    or "Raster output differs" not in masked.stderr):
                raise RuntimeError(masked.stdout + masked.stderr)
            print(f"Wave64 lane mutation {lanes} on {gate_device[2]} suppressed both draws and changed 3456 pixels")
        for wrong_material in (False, True):
            install_scene(folder, read_scene(native, 3, second=True, wrong_multiplier=not wrong_material),
                          wrong_material=wrong_material)
            run = render(gpu=selected)
            counted = 1728 if wrong_material else 864
            rows = raster_records(run.stdout)
            if run.returncode != 1 or len(rows) != 1 or int(rows[0][5]) != counted:
                raise RuntimeError(run.stdout + run.stderr)
            print(f"negative second draw, wrong_material={wrong_material}: {counted} changed pixels")

        for vertices, overflow, counted in ((3, False, 1728), (0, True, 3456)):
            install_scene(folder, read_scene(native, vertices, overflow=overflow))
            run = render(gpu=selected)
            rows = raster_records(run.stdout)
            if run.returncode != 1 or len(rows) != 1 or int(rows[0][5]) != counted:
                raise RuntimeError(run.stdout + run.stderr)
            if "Raster output differs" not in run.stderr:
                raise RuntimeError(run.stdout + run.stderr)
            print(f"negative vertices={vertices}, signed_overflow={overflow}: {counted} changed pixels")

        packet_file = folder / "draw.bin"
        packet_file.write_bytes(packet_file.read_bytes()[:-1])
        run = render(gpu=selected)
        if run.returncode != 1 or raster_records(run.stdout) or "Incomplete indirect draw packet" not in run.stderr:
            raise RuntimeError(run.stdout + run.stderr)
        print("truncated indirect packet rejected")

        install_scene(folder, read_scene(native, 3, first_vertex=1))
        run = render(gpu=selected)
        if run.returncode != 1 or raster_records(run.stdout) or "Indirect draw exceeds" not in run.stderr:
            raise RuntimeError(run.stdout + run.stderr)
        print("out-of-range indirect packet rejected")


if __name__ == "__main__":
    main()
