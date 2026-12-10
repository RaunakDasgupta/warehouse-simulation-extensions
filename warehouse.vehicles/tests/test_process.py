import importlib.util
import io
import json
from pathlib import Path
import queue
import unittest
from unittest.mock import MagicMock, patch

spec = importlib.util.spec_from_file_location(
    "nav2_process", Path(__file__).parents[1] / "forklift_nav2" / "process.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class ProcessTests(unittest.TestCase):
    def setUp(self):
        patcher = patch.object(module, "_ProcessJob")
        self.job_type = patcher.start()
        self.addCleanup(patcher.stop)
        patcher = patch.object(module.psutil, "Process")
        self.process_type = patcher.start()
        self.addCleanup(patcher.stop)

    def test_cleanup_releases_owned_descendants_after_launcher_has_exited(self):
        process = module.RosProcess.__new__(module.RosProcess)
        process.process = MagicMock(**{"poll.return_value": 0})
        process.reader = MagicMock()
        process._job = MagicMock()
        process._job_assigned = True
        process.close()
        process._job.close.assert_called_once()

    def test_launch_isolated_ros_python_without_isaac_python_hooks(self):
        with patch.object(module.shutil, "which", return_value="pixi.exe"), \
                patch.object(module.Path, "is_file", return_value=True), \
                patch.dict(module.os.environ, {"PYTHONPATH": r"C:\isaacsim\site",
                                               "PYTHONEXE": r"C:\isaacsim\kit\python\python.exe"}), \
                patch.object(module.subprocess, "Popen") as popen, \
                patch.object(module.threading, "Thread"):
            module.RosProcess("client.py")
        self.job_type.return_value.assign.assert_called_once_with(popen.return_value.pid)
        self.process_type.return_value.resume.assert_called_once()
        self.assertTrue(popen.call_args.kwargs["creationflags"] & 0x00000004)
        environment = popen.call_args.kwargs["env"]
        self.assertNotIn("PYTHONPATH", environment)
        self.assertNotIn("PYTHONEXE", environment)
        self.assertIn("--as-is", popen.call_args.args[0])

    def test_reader_preserves_events_and_reports_logs_and_exit(self):
        process = module.RosProcess.__new__(module.RosProcess)
        process.events, process.messages = queue.Queue(), True
        process.process = MagicMock(stdout=io.StringIO(
            '{"event":"ready"}\nnot json\n[]\n'), **{"wait.return_value": 9})
        process._read()
        self.assertEqual([process.events.get()["event"] for _ in range(4)],
                         ["ready", "log", "log", "exit"])

    def test_already_activated_workspace_does_not_repeat_windows_activation(self):
        prefix = Path(r"C:\ros\.pixi\envs\default")
        with patch.dict(module.os.environ, {"FORKLIFT_NAV2_PIXI_WORKSPACE": r"C:\ros",
                                           "CONDA_PREFIX": str(prefix)}), \
                patch.object(module.Path, "is_file", return_value=True), \
                patch.object(module.shutil, "which", return_value="pixi.exe"), \
                patch.object(module.subprocess, "Popen") as popen, \
                patch.object(module.threading, "Thread"):
            module.RosProcess("client.py")
        self.assertEqual(popen.call_args.args[0][:3], [str(prefix / "python.exe"), "-u", "client.py"])

    def test_send_rejects_exited_client_and_flushes_live_command(self):
        process = module.RosProcess.__new__(module.RosProcess)
        process.process = MagicMock(**{"poll.return_value": 1})
        with self.assertRaisesRegex(RuntimeError, "not running"):
            process.send("cancel")
        process.process.poll.return_value = None
        process.send("navigate", goals=[[1, 2, 3]])
        self.assertEqual(json.loads(process.process.stdin.write.call_args.args[0]),
                         {"command": "navigate", "goals": [[1, 2, 3]]})
        process.process.stdin.flush.assert_called_once()

    def test_cleanup_handles_exit_between_poll_and_pid_lookup(self):
        process = module.RosProcess.__new__(module.RosProcess)
        process.process = MagicMock(**{"poll.return_value": None})
        process.reader = MagicMock()
        process._job = MagicMock()
        process._job_assigned = False
        with patch.object(module.psutil, "Process", side_effect=module.psutil.NoSuchProcess(1)), \
                patch.object(module.psutil, "wait_procs", return_value=([], [])):
            process.close()
        process.reader.join.assert_called_once()
        process.process.stdout.close.assert_called_once()

    def test_failed_spawn_releases_job_and_preserves_error(self):
        with patch.object(module.shutil, "which", return_value="pixi.exe"), \
                patch.object(module.Path, "is_file", return_value=True), \
                patch.object(module.subprocess, "Popen", side_effect=OSError("spawn failed")):
            with self.assertRaisesRegex(OSError, "spawn failed"):
                module.RosProcess("client.py")
        self.job_type.return_value.close.assert_called_once()


class ProcessJobTests(unittest.TestCase):
    def setUp(self):
        self.api = MagicMock()
        self.api.CreateJobObjectW.return_value = 10
        self.api.OpenProcess.return_value = 20
        patcher = patch.object(module.ctypes, "WinDLL", return_value=self.api)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_job_owns_only_assigned_process_and_closes_once(self):
        job = module._ProcessJob()
        limits = self.api.SetInformationJobObject.call_args.args[2]._obj
        self.assertEqual(limits.basic.flags & 0x2000, 0x2000)
        job.assign(123)
        self.api.AssignProcessToJobObject.assert_called_once_with(10, 20)
        self.api.CloseHandle.assert_called_once_with(20)
        job.close()
        job.close()
        self.assertEqual(self.api.CloseHandle.call_count, 2)
        self.api.CloseHandle.assert_called_with(10)

    def test_configuration_failure_releases_job(self):
        self.api.SetInformationJobObject.return_value = False
        with self.assertRaises(OSError):
            module._ProcessJob()
        self.api.CloseHandle.assert_called_once_with(10)

    def test_assignment_failure_releases_process_handle_and_is_not_silenced(self):
        self.api.AssignProcessToJobObject.return_value = False
        job = module._ProcessJob()
        with self.assertRaises(OSError):
            job.assign(123)
        self.api.CloseHandle.assert_called_once_with(20)
        job.close()
