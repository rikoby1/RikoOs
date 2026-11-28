import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SOURCE = Path(__file__).resolve().parent
SHELL = os.environ.get("RIKO_TEST_SH") or (None if sys.platform == "win32" else "/bin/sh")
ISO = "live-image-amd64.hybrid.iso"


class BootConfigTests(unittest.TestCase):
    def test_minimal_image_requests_live_user_helper_and_failsafe(self):
        packages = (SOURCE / "config/package-lists/riko.list.chroot").read_text().splitlines()
        self.assertIn("user-setup", packages)
        self.assertIn("live-config-systemd", packages)
        self.assertIn("libpam-systemd", packages)
        build = (SOURCE / "build.sh").read_text()
        self.assertIn('nomodeset riko.textmode=1"', build)
        self.assertFalse((SOURCE / "config/includes.chroot/etc/pam.d").exists())


@unittest.skipUnless(SHELL, "POSIX shell required, or set RIKO_TEST_SH")
class BootShellTests(unittest.TestCase):
    def run_shell(self, program, *args):
        return subprocess.run(
            [SHELL, "-c", "PATH=/usr/bin:$PATH; export PATH; " + program, "boot-test", *args],
            text=True, capture_output=True, check=False,
        )

    def test_profile_leaves_shell_on_x_failure_and_skips_other_sessions(self):
        profile = SOURCE / "config/includes.chroot/etc/skel/.riko-session"
        program = '''
session_tty=$2
cmdline=$3
tty() { printf '%s\n' "$session_tty"; }
cat() { printf '%s\n' "$cmdline"; }
startx() { printf 'launch %s\n' "$*"; return 1; }
DISPLAY=$4
. "$1"
printf '%s\n' shell-available
'''
        for tty_name, cmdline, display, starts in (
            ("/dev/tty1", "boot=live", "", True),
            ("/dev/tty1", "boot=live riko.textmode=1", "", False),
            ("/dev/tty2", "boot=live", "", False),
            ("/dev/tty1", "boot=live", ":1", False),
        ):
            with self.subTest(tty=tty_name, cmdline=cmdline, display=display):
                run = self.run_shell(program, profile.as_posix(), tty_name, cmdline, display)
                self.assertEqual(run.returncode, 0, run.stderr)
                self.assertIn("shell-available", run.stdout)
                self.assertEqual("launch /usr/bin/python3 /opt/riko/console.py" in run.stdout, starts)
                self.assertEqual("graphics failed" in run.stderr, starts)

    def test_export_stages_named_artifacts_and_rejects_bad_checksums(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            build, destination = root / "private build", root / "stage output"
            build.mkdir()
            destination.mkdir()
            script = SOURCE / "export-image.sh"
            image = build / ISO
            image.write_bytes(b"small synthetic export")
            manifest = build / "image.sha256"
            digest = hashlib.sha256(image.read_bytes()).hexdigest()

            def stage():
                return self.run_shell('sh "$1" "$2" "$3" "$(id -u)" "$(id -g)"',
                                      script.as_posix(), build.as_posix(), destination.as_posix())

            for data in (f"{digest}  unintended.iso\n", f"{'0' * 64}  {ISO}\n"):
                manifest.write_bytes(data.encode())
                self.assertNotEqual(stage().returncode, 0)
                self.assertEqual(list(destination.iterdir()), [])

            manifest.write_bytes(f"{digest}  {ISO}\n".encode())
            run = stage()
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertEqual(sorted(path.name for path in destination.iterdir()), sorted([ISO, "image.sha256"]))
            self.assertEqual((destination / ISO).read_bytes(), image.read_bytes())
            self.assertEqual((destination / "image.sha256").read_bytes(), manifest.read_bytes())
            if os.name == "posix":
                self.assertEqual((destination / ISO).stat().st_uid, os.getuid())
                self.assertEqual((destination / ISO).stat().st_gid, os.getgid())
