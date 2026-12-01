"""Verify a generated video from DirectStorage through Vulkan readback."""
import argparse
from itertools import groupby
from pathlib import Path
import struct
import subprocess
import tempfile

from runtime.check_native_gateway import NativeGateway

from .check import ROOT, build
from .check_integration import raster_records
from .fixture_shader import make_container
from .rdna2_scalar import lower
from .rle8 import decode as decode_rle8
from .shader_container import extract_native_stages


WIDTH, HEIGHT = 128, 96
FRAME_BYTES = WIDTH * HEIGHT * 4
PIXELS = WIDTH * HEIGHT
HEADER = b"YUV4MPEG2 W128 H96 F24:1 Ip A1:1 C"
CHROMA = {"444": 1, "420jpeg": 2}
FRAME = b"FRAME\n"
STAGE_SIZE = struct.Struct("<I")
BOOT_HEADER = struct.Struct("<II")
SWATCHES = (
    ((16, 128, 128), (0, 0, 0)),
    ((235, 128, 128), (255, 255, 255)),
    ((100, 160, 128), (98, 85, 162)),
    ((100, 128, 160), (149, 72, 98)),
    ((100, 96, 128), (98, 110, 33)),
    ((100, 128, 96), (47, 124, 98)),
    ((81, 90, 240), (255, 0, 0)),
    ((41, 240, 110), (0, 0, 255)),
)


def rle8_luma(plane):
    output = bytearray()
    for y in reversed(range(HEIGHT)):
        row = plane[y * WIDTH:(y + 1) * WIDTH]
        for value, run in groupby(row):
            output.extend((sum(1 for _ in run), value))
        output += b"\0\0"
    return output + b"\0\1"


def source_frame(index, *, overlay_period=4, chroma="444", codec="raw"):
    planes = [bytearray() for _ in range(3)]
    oracle = bytearray()
    step = CHROMA[chroma]
    for y in range(HEIGHT):
        for x in range(WIDTH):
            tile = x // (WIDTH // 4) + 4 * (y // (HEIGHT // 2))
            yuv, rgb = SWATCHES[(tile + index) % len(SWATCHES)]
            planes[0].append(yuv[0])
            if x % step == 0 and y % step == 0:
                planes[1].append(yuv[1])
                planes[2].append(yuv[2])
            if y < 8 and (x // 16) % overlay_period == 0:
                rgb = (255, 255, 255)
            oracle.extend((*rgb, 255))
    if codec == "rle8":
        encoded = rle8_luma(planes[0])
        planes[0] = STAGE_SIZE.pack(len(encoded)) + encoded
    return FRAME + b"".join(planes), bytes(oracle)


def video_frames(clip, *, codec="raw"):
    """Read the bounded progressive 444 and 420jpeg fixture profiles."""
    header, delimiter, _ = clip.partition(b"\n")
    if not delimiter or not header.startswith(HEADER):
        raise ValueError("Unsupported YUV4MPEG2 fixture header")
    mode = header[len(HEADER):]
    if mode == b"444":
        step = 1
    elif mode == b"420jpeg":
        step = 2
    else:
        raise ValueError("Unsupported YUV4MPEG2 fixture chroma")
    cursor = len(header) + len(delimiter)
    chroma_width = WIDTH // step
    chroma_pixels = PIXELS // (step * step)
    for _ in range(2):
        start = cursor + len(FRAME)
        if clip[cursor:start] != FRAME:
            raise ValueError("Incomplete YUV4MPEG2 frame")
        if codec == "rle8":
            if len(clip) - start < STAGE_SIZE.size:
                raise ValueError("Incomplete YUV4MPEG2 frame")
            luma_size, = STAGE_SIZE.unpack_from(clip, start)
            start += STAGE_SIZE.size
        else:
            luma_size = PIXELS
        chroma_start = start + luma_size
        end = chroma_start + 2 * chroma_pixels
        if end > len(clip):
            raise ValueError("Incomplete YUV4MPEG2 frame")
        luma = clip[start:chroma_start]
        if codec == "rle8":
            luma = decode_rle8(luma, WIDTH, HEIGHT)
        luma_rgba = bytearray(4 * PIXELS)
        chroma_rgba = bytearray(4 * chroma_width * (HEIGHT // step))
        luma_rgba[0::4] = luma
        chroma_rgba[0::4] = clip[chroma_start:chroma_start + chroma_pixels]
        chroma_rgba[1::4] = clip[chroma_start + chroma_pixels:end]
        cursor = end
        yield luma_rgba, chroma_rgba
    if cursor != len(clip):
        raise ValueError("Trailing YUV4MPEG2 fixture data")


def read_boot_clip(native, clip, overlay_instruction, *, codec):
    # S_ADD_U32 writes s0, followed by S_ENDPGM.
    shader = make_container(struct.pack("<2I", overlay_instruction, 0xbf810000))
    header = BOOT_HEADER.pack(len(shader), int(codec == "rle8"))
    data = native.run_fixture(expected=header + shader + clip, cancel_decoy=True)
    size, codec_id = BOOT_HEADER.unpack_from(data)
    end = BOOT_HEADER.size + size
    if end > len(data):
        raise ValueError("Truncated video overlay shader")
    if codec_id not in (0, 1):
        raise ValueError("Unsupported video plane codec")
    stage, = extract_native_stages(data[BOOT_HEADER.size:end])
    if stage.shader_kind != 0:
        raise ValueError("Expected a video overlay pixel stage")
    return data[end:], stage.code, "rle8" if codec_id else "raw"


def install_overlay(folder, code):
    source = folder / "video.frag"
    body = "\n".join(lower(code))
    source.write_text((ROOT / "video.frag").read_text(encoding="utf-8") +
                      f"\nuint overlayPeriod() {{\n{body}\nreturn s0;\n}}\n", encoding="utf-8")
    compile_shader(source, folder / "scene.frag.spv")


def compile_shader(source, module):
    subprocess.run(["glslc", "--target-env=vulkan1.1", source, "-o", module], check=True)
    subprocess.run(["spirv-val", "--target-env", "vulkan1.1", module], check=True)


def pixel_diff(first, second):
    return sum(first[i:i + 4] != second[i:i + 4] for i in range(0, FRAME_BYTES, 4))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--present", type=int, metavar="GPU", help="Present the verified frames on this Vulkan GPU")
    parser.add_argument("--chroma", choices=tuple(CHROMA), default="444")
    parser.add_argument("--codec", choices=("raw", "rle8"), default="raw", help="Codec for the synthetic luma plane")
    args = parser.parse_args()
    if args.present is not None and args.present < 0:
        parser.error("--present requires a nonnegative GPU index")
    samples, expected = zip(*(source_frame(index, chroma=args.chroma, codec=args.codec) for index in range(2)))
    clip = HEADER + args.chroma.encode("ascii") + b"\n" + b"".join(samples)
    NativeGateway.setUpClass()
    native = NativeGateway()
    loaded, overlay, codec = read_boot_clip(native, clip, 0x80008282, codec=args.codec)
    frames = list(video_frames(loaded, codec=codec))
    try:
        list(video_frames(loaded[:-1], codec=codec))
    except ValueError as failure:
        if str(failure) != "Incomplete YUV4MPEG2 frame":
            raise
    else:
        raise RuntimeError("Truncated clip was accepted")

    renderer = build()
    with tempfile.TemporaryDirectory() as directory:
        folder = Path(directory)

        def write_frame(stem, frame, oracle):
            luma, chroma = frame
            (folder / f"{stem}.y").write_bytes(luma)
            (folder / f"{stem}.uv").write_bytes(chroma)
            (folder / f"{stem}.expected").write_bytes(oracle)

        compile_shader(ROOT / "video.vert", folder / "scene.vert.spv")
        install_overlay(folder, overlay)
        if args.present is not None:
            for index, (frame, oracle) in enumerate(zip(frames, expected)):
                write_frame(f"video.{index}", frame, oracle)
            run = subprocess.run([renderer, folder, "on", str(args.present), "video-present"],
                                 text=True, capture_output=True, timeout=60)
            lines = run.stdout.splitlines()
            presented = [line.split("\t")[:3] for line in lines if line.startswith("present\t")]
            if (run.returncode or "validation_errors\t0" not in lines
                    or presented != [["present", str(args.present), str(i)] for i in range(2)]):
                raise RuntimeError(run.stdout + run.stderr)
            print(run.stdout, end="")
            return

        oracle_path = folder / "video.expected"

        def render(gpu="-1"):
            return subprocess.run([renderer, folder, "on", gpu, "video-frame"],
                                  capture_output=True, text=True, timeout=60)

        devices = None
        for frame_index, (frame, oracle) in enumerate(zip(frames, expected)):
            write_frame("video", frame, oracle)
            run = render()
            rows = raster_records(run.stdout)
            indices = [row[1] for row in rows]
            if (run.returncode or not indices or (devices is not None and indices != devices)
                    or any(int(row[5]) for row in rows)
                    or "validation_errors\t0" not in run.stdout.splitlines()):
                raise RuntimeError(run.stdout + run.stderr)
            devices = indices
            for row in rows:
                print(f"{row[2]} frame {frame_index}: {WIDTH * HEIGHT} matched pixels")

        def expect_difference(count=None):
            run = render(devices[0])
            rows = raster_records(run.stdout)
            mismatched = int(rows[0][5]) if len(rows) == 1 else 0
            if (run.returncode != 1 or not mismatched or (count is not None and mismatched != count)
                    or "Raster output differs" not in run.stderr):
                raise RuntimeError(run.stdout + run.stderr)
            return mismatched

        oracle_path.write_bytes(expected[0])
        frame_difference = pixel_diff(*expected)
        expect_difference(frame_difference)
        print(f"out-of-order frame control differed at {frame_difference} pixels")

        write_frame("video", (frames[1][0], frames[0][1]), expected[1])
        print(f"wrong chroma resource differed at {expect_difference()} pixels")

        (folder / "video.uv").write_bytes(frames[-1][1][:-1])
        short = render(devices[0])
        if (short.returncode != 1 or raster_records(short.stdout)
                or "Video frame must contain exactly one" not in short.stderr):
            raise RuntimeError(short.stdout + short.stderr)
        print("truncated clip and YUV upload rejected before drawing")

        changed_clip, changed_overlay, changed_codec = read_boot_clip(native, clip, 0x80008081, codec=args.codec)
        write_frame("video", list(video_frames(changed_clip, codec=changed_codec))[1], expected[1])
        install_overlay(folder, changed_overlay)
        _, changed = source_frame(1, overlay_period=1, chroma=args.chroma)
        overlay_difference = pixel_diff(expected[1], changed)
        expect_difference(overlay_difference)
        print(f"storage-backed shader mutation differed at {overlay_difference} pixels")


if __name__ == "__main__":
    main()
