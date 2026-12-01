import subprocess
import unittest
from unittest.mock import patch

from runtime import launch


class RuntimeLaunchTests(unittest.TestCase):
    def test_verification_stops_at_the_first_failing_stage(self):
        with patch.object(launch, "run_stage", side_effect=[0, 0, 21]) as run:
            self.assertEqual(launch.verify(0), 21)
            self.assertEqual([call.args for call in run.call_args_list], [
                ("unittest", "tests.test_amd64_unwind", "tests.test_seh_snapshot"),
                ("runtime.check_native_gateway",), ("runtime.check_fault_worker",),
            ])

    def test_stage_timeout_terminates_the_worker_process_group(self):
        with (patch.object(launch.subprocess, "Popen") as start,
              patch.object(launch.os, "killpg", create=True) as kill,
              patch.object(launch.signal, "SIGKILL", 9, create=True)):
            worker = start.return_value.__enter__.return_value
            worker.pid = 123
            worker.wait.side_effect = [subprocess.TimeoutExpired("fixture", 1), -9]
            with self.assertRaises(subprocess.TimeoutExpired):
                launch.run_stage("runtime.check_fault_worker", timeout=1)
            kill.assert_called_once_with(123, launch.signal.SIGKILL)
            self.assertTrue(start.call_args.kwargs["start_new_session"])
