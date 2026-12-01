"""Verify AMD64 security-cookie setup through the general PE launcher."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from .fixture_pe import make_security_cookie_client, make_security_cookie_fixture


def main():
    launcher = ("runtime.launch", "run") if sys.platform == "linux" else ("runtime.application",)
    cases = (
        ({}, "--trusted-test", None),
        ({"library": True}, "--trusted-test", None),
        ({"guard_flags": 0x100}, "--preflight", "unsupported PE load configuration"),
        ({"cookie_rva": 0x20c0}, "--preflight", "overlaps relocation or IAT data"),
    )
    with TemporaryDirectory(prefix="riko-cookie-") as directory:
        image = Path(directory) / "cookie.exe"
        for options, action, error in cases:
            fixture = make_security_cookie_fixture(**options)
            arguments = [str(image), action]
            if options.get("library"):
                library = image.with_name("fixture.dll")
                library.write_bytes(fixture)
                fixture = make_security_cookie_client()
                arguments.extend(("--dll", str(library)))
            image.write_bytes(fixture)
            result = subprocess.run([sys.executable, "-m", *launcher, *arguments],
                                    text=True, capture_output=True, timeout=120)
            events = [json.loads(line) for line in result.stdout.splitlines() if line.startswith("{")]
            returns = [event["value"] for event in events if event["event"] == "guest_result"]
            if error is None:
                valid = result.returncode == 0 and returns == [0]
            else:
                valid = result.returncode != 0 and error in result.stdout + result.stderr and not returns
            if not valid:
                raise RuntimeError(f"PE cookie case {options} failed:\n{result.stdout}{result.stderr}")
    print("PE cookies initialized before EXE and DLL entry; invalid load configurations rejected")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
