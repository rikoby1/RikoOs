"""Linux runtime entry point for PE inspection and owned startup verification."""
import argparse
from contextlib import suppress
import os
from pathlib import Path
import platform
import signal
import subprocess
import sys


ROOT = Path(__file__).resolve().parent.parent


def run_stage(module, *arguments, timeout=180):
    print(f"runtime stage {module}", file=sys.stderr, flush=True)
    with subprocess.Popen([sys.executable, "-m", module, *arguments],
                          cwd=ROOT, start_new_session=True) as worker:
        try:
            status = worker.wait(timeout=timeout)
        except (subprocess.TimeoutExpired, KeyboardInterrupt):
            with suppress(ProcessLookupError):
                os.killpg(worker.pid, signal.SIGKILL)
            worker.wait()
            raise
    if status < 0:
        return 128 - status
    return status


def verify(gpu):
    stages = (
        ("unittest", "tests.test_amd64_unwind", "tests.test_seh_snapshot"),
        ("runtime.check_native_gateway",),
        ("runtime.check_fault_worker",),
        ("graphics.check_integration", "--index32", "--present", str(gpu)),
    )
    for module, *arguments in stages:
        status = run_stage(module, *arguments)
        if status:
            return status
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    inspect = actions.add_parser("inspect", help="Stage PE metadata in non-executable memory")
    inspect.add_argument("image", type=Path)
    run = actions.add_parser("run", help="Run a trusted, separately linked AMD64 PE")
    run.add_argument("image", type=Path)
    run.add_argument("--dll", action="append", type=Path, default=[])
    run.add_argument("--preflight", action="store_true")
    run.add_argument("--trusted-test", action="store_true",
                     help="Run native code trusted to execute with your OS permissions")
    run.add_argument("--assets", type=Path, help="Expose a read-only guest asset directory")
    run.add_argument("--gpu", type=int, choices=range(32), metavar="INDEX", help="Enable Vulkan presentation")
    run.add_argument("--vulkan", action="store_true", help="Enable the Win64 Vulkan loader startup profile")
    run.add_argument("--d3d12", action="store_true", help="Enable the scoped D3D12 device and resource profile")
    run.add_argument("--dxgi", action="store_true", help="Enable windowed D3D12 swapchains with --d3d12")
    run.add_argument("--dxil-spirv", type=Path, help="Trusted host dxil-spirv executable for the D3D12 root profile")
    run.add_argument("--directstorage", action="store_true", help="Enable scoped DirectStorage COM with --assets")
    owned = actions.add_parser("verify", help="Run the project-owned native, fault and Vulkan checks")
    owned.add_argument("--gpu", type=int, default=0, help="Vulkan device index")
    args = parser.parse_args(argv)
    if sys.platform != "linux" or platform.machine().lower() not in ("amd64", "x86_64"):
        parser.error("The runtime launcher requires Linux AMD64")
    try:
        if args.action == "inspect":
            return run_stage("runtime.startup_check", str(args.image.resolve()), "--dependencies", "--stage-image")
        if args.action == "run":
            if not args.preflight and not args.trusted_test:
                parser.error("Execution requires --trusted-test")
            command = [str(args.image.resolve())]
            for path in args.dll:
                command.extend(("--dll", str(path.resolve())))
            if args.assets is not None:
                command.extend(("--assets", str(args.assets.resolve())))
            if args.gpu is not None:
                command.extend(("--gpu", str(args.gpu)))
            if args.vulkan:
                command.append("--vulkan")
            if args.d3d12:
                command.append("--d3d12")
            if args.dxgi:
                command.append("--dxgi")
            if args.dxil_spirv:
                command.extend(("--dxil-spirv", str(args.dxil_spirv.resolve())))
            if args.directstorage:
                command.append("--directstorage")
            command.append("--preflight" if args.preflight else "--trusted-test")
            return run_stage("runtime.application", *command)
        if args.gpu < 0:
            parser.error("--gpu must be nonnegative")
        if not os.environ.get("DISPLAY"):
            parser.error("verify requires an X11 or Xwayland display")
        return verify(args.gpu)
    except subprocess.TimeoutExpired as error:
        print(f"Runtime stage timed out after {error.timeout} seconds", file=sys.stderr)
        return 124
    except KeyboardInterrupt:
        return 130
    except OSError as error:
        print(f"Runtime launch failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
