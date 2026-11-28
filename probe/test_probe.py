import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from package import inventory
import rikoprobe


class ProbeTest(unittest.TestCase):
    def test_package_without_payload_parsing(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "MicrosoftGame.Config").write_text("<Game><SMTEnabled>true</SMTEnabled></Game>")
            (root / "appxmanifest.xml").write_text('<Package xmlns="a"><Identity Version="1.1"/></Package>')
            (root / "layout_x.xml").write_text("<Package><Chunk/><Chunk/></Package>")
            (root / "levels.rpf").write_bytes(bytes(256))
            report, sample_file = inventory(root)
            self.assertEqual(report["regular_files"], 4)
            self.assertEqual(report["config"]["SMTEnabled"], "true")
            self.assertEqual(report["layout_element_counts"][0]["Chunk"], 2)
            self.assertEqual(report["root_rpf_bytes"]["levels.rpf"], 256)
            self.assertEqual(sample_file, root / "levels.rpf")

    def test_unreadable_package_still_records_hardware(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "game"
            root.mkdir()
            target = root.parent / "result.json"
            argv = ["probe", "--output", str(target), "--game-root", str(root), "--read-benchmark"]
            if os.name == "nt":
                target_module, volume_fn, collect_fn = "winprobe", "volume", "collect"
            else:
                target_module, volume_fn, collect_fn = "rikoprobe", "linux_volume", "linux"
            with patch.object(sys, "argv", argv), patch("rikoprobe.vulkan_devices", return_value=[]), \
                 patch("rikoprobe.nvidia", return_value=[]), patch(target_module + "." + collect_fn, return_value={}), \
                 patch(target_module + "." + volume_fn, return_value={"transport": "USB"}):
                self.assertEqual(rikoprobe.main(), 1)
            report = json.loads(target.read_text(encoding="utf-8"))
            self.assertIn("hardware", report)
            self.assertIn("unavailable", report["storage_benchmark"])
            self.assertEqual(list(root.iterdir()), [])

    def test_output_in_package_refused(self):
        with tempfile.TemporaryDirectory() as temp:
            dest = Path(temp) / "output"
            args = [sys.executable, rikoprobe.__file__, "--game-root", temp, "--output", str(dest)]
            self.assertEqual(subprocess.run(args, capture_output=True).returncode, 2)
            self.assertFalse(dest.exists())


if __name__ == "__main__":
    unittest.main()
