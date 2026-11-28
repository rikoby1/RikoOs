import struct
import sys
import tempfile
import time
import unittest
import wave
from pathlib import Path
from unittest.mock import patch, Mock

APP = Path(__file__).resolve().parent / "app"
sys.path.insert(0, str(APP))

from devices import command_for_event, EVENT, write_tone
from storage import candidates, current_data, data_layout, detect_games, inspect_folder, paired, MARKERS


class MediaTests(unittest.TestCase):
    def test_data_gates_require_sibling_partition_and_same_disk_generation(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            def make(disk, partition):
                node = base / disk / partition
                node.mkdir(parents=True)
                (node / "partition").touch()
                return node, "173"
            game = make("usb1/sda", "sda1")
            data = make("usb1/sda", "sda2")
            other = make("usb1/sdb", "sdb1")
            internal = make("nvme", "nvme0n1p1")
            self.assertTrue(paired(game, data))
            for bad in (game, other, internal, (data[0], "174"), (data[0].parent, "173")):
                self.assertFalse(paired(game, bad))

    def test_data_rejects_game_or_unrelated_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "lost+found").mkdir()
            (root / "RikoOS-Data").mkdir()
            data_layout(root)
            (root / "data.rpf").touch()
            with self.assertRaises(ValueError):
                data_layout(root)

    def test_data_revalidates_mounts_space_and_generation(self):
        import json
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            game = root / "sda1"
            game.mkdir()
            volume = root / "volume"
            volume.mkdir()
            node = root / "sda2"
            node.mkdir()
            (node / "partition").touch()
            sequence = root / "diskseq"
            sequence.write_text("8")
            (root / "status.json").write_text(json.dumps(dict(
                ready=True, partition="sda2", game="sda1", sequence="8", device=volume.stat().st_dev)))
            with patch("storage.DATA_ROOT", root), patch("storage.SYS", root), \
                    patch.object(Path, "is_mount", return_value=True) as mounted, \
                    patch("storage.os.statvfs", create=True, return_value=Mock(f_flag=0, f_frsize=4096, f_bavail=20)) as info, \
                    patch("storage.os.ST_RDONLY", 1, create=True):
                self.assertEqual(current_data(game), volume / "RikoOS-Data")
                info.return_value.f_bavail = 0
                with self.assertRaisesRegex(ValueError, "dolu"):
                    current_data(game)
                info.return_value.f_bavail = 20
                info.return_value.f_flag = 1
                with self.assertRaisesRegex(ValueError, "salt okunur"):
                    current_data(game)
                sequence.write_text("9")
                with self.assertRaisesRegex(ValueError, "kimliği"):
                    current_data(game)
                sequence.write_text("8")
                mounted.return_value = False
                with self.assertRaisesRegex(ValueError, "bağlantısı"):
                    current_data(game)

    def test_usb_parent_and_boot_exclusion(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            usb = root / "usb1"
            boot, game, inner = usb / "sda", usb / "sdb", root / "nvme0n1"
            nodes = []
            for disk in (boot, game, inner):
                part = disk / (disk.name + "1")
                part.mkdir(parents=True)
                (part / "partition").touch()
                nodes.extend([disk, part])
            self.assertEqual(candidates(nodes, boot), [game / "sdb1"])
            self.assertEqual(candidates(nodes, inner), [])
            self.assertEqual(candidates([boot, game, inner], boot), [game])

    def test_discovery_and_manual_nested_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            mount = Path(tmp)
            for rel in ("known", "games/nested"):
                game = mount / rel
                game.mkdir(parents=True)
                for marker in MARKERS:
                    (game / marker).touch()
            self.assertEqual(detect_games(mount), [(mount / "known").resolve()])
            self.assertEqual(inspect_folder(mount, "games/nested"), (mount / "games/nested").resolve())
            for invalid in (str(mount.absolute()), "../", "games"):
                with self.assertRaises(ValueError):
                    inspect_folder(mount, invalid)

    def test_foreign_storage_identity_is_rejected(self):
        from console import Console
        with tempfile.TemporaryDirectory() as tmp:
            mount = Path(tmp)
            ui = Console.__new__(Console)
            ui.game = mount / "removed"
            ui.drive_id = mount, "removed", -1
            with patch("console.mounted_roots", return_value=[mount]):
                with self.assertRaises(ValueError):
                    ui.locate()
            self.assertIsNone(ui.game)


class DeviceTests(unittest.TestCase):
    def test_pad_events(self):
        for kind, number, value, expected in ((1, 0, 1, "select"), (1, 1, 1, "back"),
                                                (2, 1, -32767, "up"), (2, 7, 32767, "down"),
                                                (2, 1, 150, None), (0x81, 0, 1, None),
                                                (1, 0, 0, None)):
            self.assertEqual(command_for_event(EVENT.pack(0, value, kind, number)), expected)

    def test_channel_isolation_and_amplitude(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.wav"
            write_tone(path)
            with wave.open(str(path)) as audio:
                self.assertEqual((audio.getnchannels(), audio.getframerate(), audio.getnframes()),
                                 (2, 48000, 48000))
                for half in range(2):
                    samples = list(struct.iter_unpack("<hh", audio.readframes(24000)))
                    self.assertEqual(max(abs(s[1-half]) for s in samples), 0)
                    self.assertEqual(max(abs(s[half]) for s in samples), 1500)

    def test_console_widgets(self):
        import tkinter as tk
        from console import Console, MENUS
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        try:
            root.withdraw()
            ui = Console(root)
            with patch("console.mounted_roots", return_value=[]):
                for i, title in enumerate(MENUS):
                    ui.select(i)
                    self.assertEqual(ui.title.cget("text"), title)
                    self.assertTrue(ui.notes.get("1.0", "end").strip())
                ui.select(0)
                self.assertIn("SSD", ui.notes.get("1.0", "end"))
                root.update_idletasks()
        finally:
            root.destroy()

    def test_console_renders_with_built_gpu(self):
        import tkinter as tk
        from console import Console
        folder = APP.parents[1] / "graphics" / "build" / "compiled"
        if not any((folder / name).is_file() for name in ("rikogpu", "rikogpu.exe")):
            self.skipTest("RikoGPU derlemesi gerekli")
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        try:
            root.withdraw()
            ui = Console(root)
            ui.select(2)
            ui.activate()
            end = time.monotonic() + 125
            while ui.gpu_task and time.monotonic() < end:
                root.update()
                time.sleep(.02)
            self.assertIn("çıkış kodu 0", ui.gpu_report)
            self.assertIn("validation_errors\t0", ui.gpu_report)
            self.assertIn("raster\t", ui.gpu_report)
        finally:
            root.destroy()


if __name__ == "__main__":
    unittest.main()
