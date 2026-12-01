"""Exercise the native storage gateway, RDNA2 lowering and a Vulkan indirect draw."""
import argparse
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile

from runtime.check_native_gateway import NativeGateway
from runtime.graphics_abi import GraphicsSession
from runtime.fixture_pe import (
    BIND_DESCRIPTOR, BIND_INDEX, BIND_PIPELINE, DRAW_INDEXED, PRESENT, REGISTER_SHADER, REGISTER_TEXTURE,
)
from runtime.scarlett_storage import E_INVALIDARG, E_INVALIDDATA, S_OK

from .check import BUILD, ROOT, build
from .fixture_shader import make_container
from .rdna2_scalar import probe_fragment
from .rdna2_wave import COMPUTE_SHADER, ENDPGM, READLANE, lower_indirect_gate
from .shader_container import extract_native_stages


DRAW = struct.Struct("<4I")
INDEXED_DRAW = struct.Struct("<3IiI")
WORD = struct.Struct("<I")
HAS_COMPUTE = 0x100
HAS_INDEXED = 0x200
HAS_WIDE_INDEX = 0x400
MATERIAL_BYTES = 16
MATERIALS = (
    bytes((0, 255, 0, 255, 255, 255, 0, 255, 255, 255, 0, 255, 0, 255, 0, 255)),
    bytes((0, 0, 128, 255, 0, 255, 128, 255, 0, 255, 128, 255, 0, 0, 128, 255)),
)


def read_scene(native, vertices, *, overflow=True, first_vertex=0, second=False,
               wrong_multiplier=False, gate_lanes=None, indexed=False, wrong_upload=False, index32=False,
               graphics=None, invalid_descriptor=False):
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
    flags = (HAS_COMPUTE if gate_lanes is not None else 0) | (HAS_INDEXED if indexed else 0)
    if index32:
        flags |= HAS_WIDE_INDEX
    payload = bytearray(WORD.pack(len(programs) | flags) if graphics is None else b"")
    for index, (count, first, words) in enumerate(programs):
        container = make_container(struct.pack(f"<{len(words)}I", *words))
        if graphics is None:  # The PE emits its own draws in the presentation path.
            if indexed:
                base = (-70000 if index32 else -1) if index == 0 else 0
                payload += INDEXED_DRAW.pack(count, 1, 1 if index == 0 else 4, base, 0)
            else:
                payload += DRAW.pack(count, 1, first, 0)
        payload += WORD.pack(len(container)) + container
    if gate_lanes is not None:
        high, low = gate_lanes
        code = struct.pack("<5I", READLANE | 4, 256 | ((128 + high) << 9),
                           READLANE | 5, 257 | ((128 + low) << 9), ENDPGM)
        container = make_container(code, kind=COMPUTE_SHADER, wave_size=64)
        payload += WORD.pack(len(container)) + container
    if indexed:
        for index in range(len(programs)):
            payload += bytes((255, 0, 255, 255)) * 4 if index and wrong_upload else MATERIALS[index]
        indices = (0, 70001, 70000, 70002, 2, 0, 1) if index32 else (0, 2, 1, 3, 2, 0, 1)
        payload += struct.pack("<7I" if index32 else "<7H", *indices)
    if graphics is not None:
        result = E_INVALIDARG if invalid_descriptor else E_INVALIDDATA if wrong_upload else S_OK
        native.run_mapped_storage(expected=bytes(payload), dynamic=True, graphics=graphics,
                                  invalid_descriptor=invalid_descriptor, expected_graphics_result=result)
        return graphics.result
    return native.run_fixture(expected=bytes(payload), cancel_decoy=True)


class GuestIndexedFrame:
    """Translate a single owned synthetic guest frame into existing renderer inputs."""

    def __init__(self, index_width, submit):
        if index_width not in (2, 4):
            raise ValueError("Unsupported guest index width")
        self.index_width = index_width
        self.submit = submit
        self.session = GraphicsSession(byte_budget=0x300, draw_limit=2)
        self.assets = None
        self.shaders, self.textures = {}, {}
        self.pipeline = self.descriptor = self.indices = None
        self.result = self.rejection = None

    def _load_assets(self, payload):
        shaders = []
        cursor = 0
        for _ in range(2):
            if len(payload) - cursor < WORD.size:
                raise ValueError("Missing streamed shader size")
            size, = WORD.unpack_from(payload, cursor)
            end = cursor + WORD.size + size
            if not size or end > len(payload):
                raise ValueError("Invalid streamed shader span")
            shaders.append(payload[cursor:end])
            cursor = end
        textures = [payload[cursor + i * MATERIAL_BYTES:cursor + (i + 1) * MATERIAL_BYTES] for i in range(2)]
        indices = payload[cursor + 2 * MATERIAL_BYTES:]
        if any(len(texture) != MATERIAL_BYTES for texture in textures) or not (
                self.index_width <= len(indices) <= 64 * self.index_width and len(indices) % self.index_width == 0):
            raise ValueError("Invalid streamed texture or index span")
        return shaders, textures, indices

    def invoke(self, operation, a, b, c, payload):
        if self.result is not None:
            return E_INVALIDARG
        try:
            if operation != DRAW_INDEXED and (b or c):
                raise ValueError("Unexpected command or operands")
            if self.assets is None:
                self.assets = self._load_assets(payload)
            shaders, textures, indices = self.assets
            if operation in (REGISTER_SHADER, REGISTER_TEXTURE):
                table, source = (self.shaders, shaders) if operation == REGISTER_SHADER else (self.textures, textures)
                if a >= len(source) or a in table:
                    raise ValueError("Invalid registration")
                kind = "shader" if operation == REGISTER_SHADER else "texture"
                uploaded = self.session.upload(kind, source[a])
                try:
                    table[a] = (self.session.create_pipeline(uploaded) if kind == "shader"
                                else self.session.create_descriptor(uploaded))
                finally:
                    self.session.release(uploaded)
            elif operation == BIND_INDEX and a == self.index_width:
                if self.indices is not None:
                    self.session.release(self.indices)
                self.indices = self.session.upload("index", indices, index_width=a)
            elif operation == BIND_PIPELINE and a in self.shaders:
                self.pipeline = self.shaders[a]
            elif operation == BIND_DESCRIPTOR and a in self.textures:
                self.descriptor = self.textures[a]
            elif operation == DRAW_INDEXED:
                base_vertex = c if c < (1 << 31) else c - (1 << 32)
                self.session.draw_indexed(self.pipeline, self.descriptor, self.indices,
                                          count=a, first=b, base_vertex=base_vertex)
            elif operation == PRESENT and a == 0:
                self.result = self.session.present(self._submit)
                return self.result
            else:
                raise ValueError(f"Unsupported operation or unregistered resource ({operation}, {a})")
        except ValueError as error:
            self.rejection = str(error)
            self.result = E_INVALIDARG
            return self.result
        return S_OK

    def _submit(self, draws):
        indices = draws[0].index_buffer
        if any(draw.index_buffer is not indices for draw in draws):
            raise ValueError("The reference renderer accepts one index buffer per frame")
        flags = HAS_INDEXED | (HAS_WIDE_INDEX if indices.index_width == 4 else 0)
        frame = (WORD.pack(len(draws) | flags)
                 + b"".join(INDEXED_DRAW.pack(draw.count, 1, draw.first, draw.base_vertex, 0)
                            + draw.pipeline.source.data for draw in draws)
                 + b"".join(draw.descriptor.source.data for draw in draws) + indices.data)
        return self.submit(frame)


def install_scene(folder, payload, *, wrong_material=False):
    if len(payload) < WORD.size:
        raise ValueError("Missing storage-backed scene header")
    header, = WORD.unpack_from(payload)
    indexed = bool(header & HAS_INDEXED)
    count = header & ~(HAS_COMPUTE | HAS_INDEXED | HAS_WIDE_INDEX)
    if count not in (1, 2):
        raise ValueError("Expected one or two storage-backed draws")
    if indexed and header & HAS_COMPUTE:
        raise ValueError("The Wave64 fixture emits non-indexed commands only")
    if not indexed and header & HAS_WIDE_INDEX:
        raise ValueError("Index width specified for a non-indexed scene")
    draw_size = INDEXED_DRAW.size if indexed else DRAW.size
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
        if len(payload) - cursor < draw_size:
            raise ValueError("Truncated storage-backed draw header")
        packets += payload[cursor:cursor + draw_size]
        cursor += draw_size
        stage = take_stage()
        if stage.shader_kind != 0:
            raise ValueError("Expected a synthetic pixel stage")
        programs.append(stage.code)
    compute = take_stage() if header & HAS_COMPUTE else None
    if indexed:
        if len(payload) - cursor < count * MATERIAL_BYTES:
            raise ValueError("Incomplete indexed material data")
        for index in range(count):
            (folder / f"material.{index}.rgba").write_bytes(payload[cursor:cursor + MATERIAL_BYTES])
            cursor += MATERIAL_BYTES
        data = payload[cursor:]
        width = 4 if header & HAS_WIDE_INDEX else 2
        if not width <= len(data) <= 64 * width or len(data) % width:
            raise ValueError("Incomplete or oversized index buffer")
        (folder / "indices.bin").write_bytes(bytes([width]) + data)
    elif cursor != len(payload):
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
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--present", type=int, metavar="GPU", help="Present the indexed scene on this Vulkan GPU")
    parser.add_argument("--index32", action="store_true", help="Use 32-bit indices in the presentation test")
    args = parser.parse_args()
    if args.present is not None and args.present < 0:
        parser.error("--present requires a nonnegative GPU index")
    NativeGateway.setUpClass()
    native = NativeGateway()
    renderer = build()

    with tempfile.TemporaryDirectory() as directory:
        folder = Path(directory)
        shutil.copyfile(BUILD / "scene.vert.spv", folder / "scene.vert.spv")

        def render(*, gpu="-1", mode="indirect"):
            return subprocess.run([renderer, folder, "on", gpu, mode], capture_output=True,
                                  text=True, timeout=60)

        if args.present is not None:
            gpu = str(args.present)
            width = 4 if args.index32 else 2

            def guest_scene(**options):
                return read_scene(native, 3, second=True, indexed=True, index32=args.index32, **options)

            def submit(frame, *, reject_pixels=False):
                install_scene(folder, frame)
                run = render(gpu=gpu, mode="indexed-present")
                lines = run.stdout.splitlines()
                presented = [line.split("\t")[:3] for line in lines if line.startswith("present\t")]
                if reject_pixels:
                    if (run.returncode != 1 or presented
                            or "Raster output differs from reference before presentation" not in run.stderr):
                        raise RuntimeError(run.stdout + run.stderr)
                    return E_INVALIDDATA
                if run.returncode or presented != [["present", gpu, "0"]] or "validation_errors\t0" not in lines:
                    raise RuntimeError(run.stdout + run.stderr)
                print(run.stdout, end="")
                return S_OK

            def forbid_submission(_):
                raise RuntimeError("Unregistered descriptor reached Vulkan")

            guest_scene(graphics=GuestIndexedFrame(width, submit))
            rejected = GuestIndexedFrame(width, forbid_submission)
            if (guest_scene(graphics=rejected, invalid_descriptor=True) != E_INVALIDARG or
                    rejected.rejection != f"Unsupported operation or unregistered resource ({BIND_DESCRIPTOR}, 2)"):
                raise RuntimeError("Guest accepted an unregistered descriptor")
            print("Guest descriptor rejection prevented a presentation request")
            wrong = GuestIndexedFrame(width, lambda frame: submit(frame, reject_pixels=True))
            guest_scene(graphics=wrong, wrong_upload=True)
            print("Incorrect storage material failed the guest presentation call")
            return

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

        install_scene(folder, read_scene(native, 3, second=True, indexed=True))
        indexed = render(mode="indexed-indirect")
        rows = raster_records(indexed.stdout)
        if (indexed.returncode or len(rows) != len(records) or any(int(row[5]) for row in rows)
                or "validation_errors\t0" not in indexed.stdout.splitlines()):
            raise RuntimeError(indexed.stdout + indexed.stderr)
        print("storage-backed indexed draws verified with distinct offsets and a signed base vertex")

        packet_file = folder / "draw.bin"
        good_packets = packet_file.read_bytes()
        for offset, value, message in (
            (8, 6, "Indexed indirect draw exceeds the bound index range"),
            (12, -3, "Indexed indirect draw exceeds the reference vertices"),
        ):
            changed = bytearray(good_packets)
            struct.pack_into("<i", changed, offset, value)
            packet_file.write_bytes(changed)
            run = render(gpu=selected, mode="indexed-indirect")
            if run.returncode != 1 or raster_records(run.stdout) or message not in run.stderr:
                raise RuntimeError(run.stdout + run.stderr)
        packet_file.write_bytes(good_packets)
        index_file = folder / "indices.bin"
        changed_indices = bytearray(index_file.read_bytes())
        struct.pack_into("<H", changed_indices, 7, 1)  # Repeat a legal vertex, collapsing the first triangle.
        index_file.write_bytes(changed_indices)
        run = render(gpu=selected, mode="indexed-indirect")
        rows = raster_records(run.stdout)
        if run.returncode != 1 or len(rows) != 1 or int(rows[0][5]) != 1728:
            raise RuntimeError(run.stdout + run.stderr)
        print("indexed range errors rejected and a legal index mutation changed 1728 pixels")

        install_scene(folder, read_scene(native, 3, second=True, indexed=True, index32=True))
        wide = render(mode="indexed-indirect")
        rows = raster_records(wide.stdout)
        if (wide.returncode or len(rows) != len(records) or any(int(row[5]) for row in rows)
                or "validation_errors\t0" not in wide.stdout.splitlines()):
            raise RuntimeError(wide.stdout + wide.stderr)
        good_indices = index_file.read_bytes()
        corrupted = bytearray(good_indices)
        struct.pack_into("<I", corrupted, 5, 0xffff0000 | 70001)
        for data, message in ((corrupted, "Indexed indirect draw exceeds the reference vertices"),
                              (good_indices[:-1], "Incomplete index buffer"),
                              (b"\x03" + good_indices[1:], "Unsupported index element width")):
            index_file.write_bytes(data)
            run = render(gpu=selected, mode="indexed-indirect")
            if run.returncode != 1 or raster_records(run.stdout) or message not in run.stderr:
                raise RuntimeError(run.stdout + run.stderr)
        print("32-bit indices retained upper bits and rejected malformed spans and widths")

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
