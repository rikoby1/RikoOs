"""Verify actual CPU faults in a disposable AMD64 worker."""
import argparse
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

from .seh_snapshot import ACCESS_VIOLATION, linux_fault

WIRE = struct.Struct("<IiiI22Q")
MAGIC = 0x52464b31


def capture(worker, operation):
    process = subprocess.run([str(worker), operation], capture_output=True, timeout=5, check=True)
    if len(process.stdout) != WIRE.size:
        raise ValueError("Invalid fault worker record length")
    magic, number, detail, source, pc, rsp, address, flags, trap, error, *gpr = WIRE.unpack(process.stdout)
    if magic != MAGIC or not pc or not rsp or rsp != gpr[4] or not address or not flags & 2:
        raise ValueError("Invalid AMD64 context from the fault worker")
    if source == 1 and sys.platform == "linux":
        record = linux_fault(number, detail, pc, address=address, trap=trap, page_error=error)
        result = record.code, record.arguments[0]
    elif source == 2 and sys.platform == "win32":
        result = number & 0xffffffff, detail
    else:
        raise ValueError("Unexpected fault source")
    expected = (ACCESS_VIOLATION, int(operation == "write"))
    if result != expected:
        raise ValueError(f"Unexpected fault for {operation}: {result!r}")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker", type=Path, help="Use a prebuilt worker executable")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        if args.worker is not None:
            worker = args.worker.resolve()
        elif sys.platform == "linux":
            worker = Path(directory) / "riko-fault"
            source = Path(__file__).with_name("fault_worker.c")
            subprocess.run(["cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
                            str(source), "-o", str(worker)], check=True)
        else:
            parser.error("--worker is required when the Linux C compiler is unavailable")
        for operation in ("read", "write"):
            code, kind = capture(worker, operation)
            print(f"{sys.platform} {operation}: {code:#010x}, access={kind}")


if __name__ == "__main__":
    main()
