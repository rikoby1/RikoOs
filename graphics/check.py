"""Build GLSL and C++ incrementally, run the reference scene, and verify GPU copies."""
import argparse
from collections import defaultdict
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import shutil
import statistics
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
BUILD_PLATFORM = "windows" if sys.platform == "win32" else sys.platform
BUILD = Path(os.environ.get("RIKO_GPU_BUILD_DIR", ROOT / "build" / f"compiled-{BUILD_PLATFORM}")).resolve()


def cmake():
    if found := shutil.which("cmake"):
        return found
    for key in ("ProgramFiles(x86)", "ProgramFiles"):
        if key in os.environ:
            installs = Path(os.environ[key]) / "Microsoft Visual Studio"
            for path in installs.glob("*/*/Common7/IDE/CommonExtensions/Microsoft/CMake/CMake/bin/cmake.exe"):
                return str(path)
    raise RuntimeError("CMake 3.20+ is required")


def build(*, stdout=None, directory=BUILD, configure=()):
    tool = cmake()
    environment = os.environ.copy()
    generator = []
    if os.name == "nt":
        installs = [Path(os.environ[k]) / "Microsoft Visual Studio"
                    for k in ("ProgramFiles(x86)", "ProgramFiles") if k in os.environ]
        setup = next((p for root in installs for p in root.glob("*/*/VC/Auxiliary/Build/vcvars64.bat")), None)
        if setup:
            # Import the SDK and compiler environment for this build process only.
            # Run a fixed command from the installed tool directory, avoiding cmd quoting of paths.
            output = subprocess.check_output("cmd /u /d /c call vcvars64.bat >nul && set",
                                             cwd=setup.parent, encoding="utf-16-le")
            for line in output.splitlines():
                name, sep, value = line.partition("=")
                if name and sep:
                    environment[name.upper()] = value
            ninja = setup.parents[3] / "Common7/IDE/CommonExtensions/Microsoft/CMake/Ninja/ninja.exe"
            if ninja.exists():
                generator = ["-G", "Ninja", f"-DCMAKE_MAKE_PROGRAM={ninja}"]
    subprocess.run([tool, "-S", ROOT, "-B", directory, *generator, "-DCMAKE_BUILD_TYPE=Release", *configure],
                   env=environment, check=True, stdout=stdout)
    subprocess.run([tool, "--build", directory, "--config", "Release"], env=environment, check=True, stdout=stdout)
    filename = "rikogpu.exe" if os.name == "nt" else "rikogpu"
    for path in (directory / filename, directory / "Release" / filename):
        if path.is_file():
            return path
    raise FileNotFoundError(filename)


def environment():
    release = platform.release().lower()
    if "microsoft" in release or "wsl" in release:
        return "wsl"
    if sys.platform.startswith("linux"):
        return "linux-physical-or-vm-unverified"
    return platform.system().lower()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-validation", action="store_true", help="Explicitly run without the validation layer")
    parser.add_argument("--gpu", type=int, choices=range(32), metavar="INDEX")
    parser.add_argument("--output", type=Path, default=BUILD / "results.json")
    args = parser.parse_args()
    result = dict(status="failed", environment=environment(), utc=datetime.now(timezone.utc).isoformat(),
                  validation_requested=not args.no_validation, sync_validation=not args.no_validation,
                  scene="sampled_triangle_128x96_descriptor_arrays_v3", devices=[], staged_transfers=[],
                  memory_heaps=[])
    try:
        command = [str(build()), str(BUILD), "off" if args.no_validation else "on"]
        if args.gpu is not None:
            command.append(str(args.gpu))
        process = subprocess.run(command, capture_output=True, text=True, timeout=120)
        if process.stderr:
            print(process.stderr, file=sys.stderr)
        batches = defaultdict(list)
        for line in process.stdout.splitlines():
            parts = line.split("\t")
            if parts[0] == "raster":
                _, idx, name, vendor, device, wrong, driver, api = parts
                result["devices"].append(dict(index=int(idx), name=name, vendor_id=hex(int(vendor)),
                                              device_id=hex(int(device)), pixels_checked=128*96,
                                              driver_version_raw=int(driver), api_version_raw=int(api),
                                              mismatched_pixels=int(wrong)))
            elif parts[0] == "transfer":
                _, source, target, size, ms = parts
                batches[int(source), int(target), int(size)].append(float(ms))
            elif parts[0] == "validation_errors":
                result["validation_errors"] = int(parts[1]) if not args.no_validation else None
            elif parts[0] == "memory":
                idx, heap, live, peak, capacity = map(int, parts[1:])
                result["memory_heaps"].append(dict(index=idx, heap=heap, live_bytes=live,
                                                   peak_bytes=peak, capacity_bytes=capacity))
            else:
                print(line, file=sys.stderr)
        for (source, target, size), times in batches.items():
            median = statistics.median(times)
            result["staged_transfers"].append(dict(source=source, target=target, bytes_per_sample=size,
                verified_samples=len(times), ms=times, median_ms=median, median_MiB_s=size*1000/(2**20*median)))
        if process.returncode:
            raise RuntimeError(f"Vulkan test exited {process.returncode}: {process.stderr[-1000:]}")
        heaps = result["memory_heaps"]
        if ({x["index"] for x in heaps} != {x["index"] for x in result["devices"]}
                or any(x["live_bytes"] or not 0 < x["peak_bytes"] <= x["capacity_bytes"] for x in heaps)):
            raise RuntimeError("Incomplete or inconsistent Vulkan allocation accounting")
        if not result["devices"] or len(batches) != len(result["devices"])**2 or any(len(x) != 5 for x in batches.values()):
            raise RuntimeError("Incomplete test output")
        negative_cmd = [command[0], str(BUILD / "negative"), command[2], str(result["devices"][0]["index"])]
        control = subprocess.run(negative_cmd, capture_output=True, text=True, timeout=60)
        bad = next((line.split("\t") for line in control.stdout.splitlines() if line.startswith("raster\t")), [])
        if control.returncode != 1 or "Raster output differs" not in control.stderr or len(bad) != 8 or int(bad[5]) != 3456:
            raise RuntimeError(f"Negative control did not reject exactly the drawn triangle: {control.stderr}")
        result["negative_control"] = dict(gpu=int(bad[1]), expected_wrong_pixels=3456,
                                          observed_wrong_pixels=int(bad[5]), rejected=True)
        result["status"] = "passed"
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as exc:
        result["error"] = str(exc)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=True))
    return int(result["status"] != "passed")


if __name__ == "__main__":
    sys.exit(main())
