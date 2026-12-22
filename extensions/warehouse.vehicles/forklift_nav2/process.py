"""Nonblocking subprocess communication with the existing pixi ROS environment."""

import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import queue
import shutil
import socket
import subprocess
import threading

import psutil


class _BasicLimits(ctypes.Structure):
    _fields_ = [
        ("process_time", ctypes.c_int64), ("job_time", ctypes.c_int64),
        ("flags", wintypes.DWORD), ("min_working_set", ctypes.c_size_t),
        ("max_working_set", ctypes.c_size_t), ("active_processes", wintypes.DWORD),
        ("affinity", ctypes.c_size_t), ("priority", wintypes.DWORD),
        ("scheduling", wintypes.DWORD),
    ]


class _ExtendedLimits(ctypes.Structure):
    _fields_ = [
        ("basic", _BasicLimits), ("io", ctypes.c_uint64 * 6),
        ("process_memory", ctypes.c_size_t), ("job_memory", ctypes.c_size_t),
        ("peak_process_memory", ctypes.c_size_t), ("peak_job_memory", ctypes.c_size_t),
    ]


class _ProcessJob:
    def __init__(self):
        self.api = ctypes.WinDLL("kernel32", use_last_error=True)
        signatures = {
            "CreateJobObjectW": (wintypes.HANDLE, [ctypes.c_void_p, wintypes.LPCWSTR]),
            "SetInformationJobObject": (wintypes.BOOL, [
                wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]),
            "OpenProcess": (wintypes.HANDLE, [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]),
            "AssignProcessToJobObject": (wintypes.BOOL, [wintypes.HANDLE, wintypes.HANDLE]),
            "CloseHandle": (wintypes.BOOL, [wintypes.HANDLE]),
        }
        for name, (result, arguments) in signatures.items():
            function = getattr(self.api, name)
            function.restype, function.argtypes = result, arguments
        self.handle = self.api.CreateJobObjectW(None, None)
        if not self.handle:
            raise ctypes.WinError()
        limits = _ExtendedLimits()
        # A non-inheritable owner handle makes Windows kill descendants if Isaac exits.
        limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not self.api.SetInformationJobObject(self.handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
            error = ctypes.WinError()
            self.close()
            raise error

    def assign(self, pid):
        process = self.api.OpenProcess(0x0101, False, pid)  # SET_QUOTA | TERMINATE
        if not process:
            raise ctypes.WinError()
        try:
            if not self.api.AssignProcessToJobObject(self.handle, process):
                raise ctypes.WinError()
        finally:
            if not self.api.CloseHandle(process):
                raise ctypes.WinError()

    def close(self):
        if self.handle is not None:
            if not self.api.CloseHandle(self.handle):
                raise ctypes.WinError()
            self.handle = None


# Every ROS process a client of the local router: on the workstation some direct peer links never formed ("Unable to connect to any
# locator of scouted peer"), and that pair alone went silent (AGV_01's cmd_vel in dry run 6, AGV_02's planner in run 7).
ZENOH_CLIENT = 'mode="client";connect/endpoints=["tcp/localhost:7447"]'


def router_problem():
    """Why no ROS message can arrive, or None. Only for the setup this package uses: an operator's own Zenoh or RMW settings are theirs."""
    if (os.environ.get("ZENOH_CONFIG_OVERRIDE", ZENOH_CLIENT) != ZENOH_CLIENT
            or os.environ.get("RMW_IMPLEMENTATION", "rmw_zenoh_cpp") != "rmw_zenoh_cpp"):
        return None
    try:
        socket.create_connection(("localhost", 7447), timeout=0.5).close()
    except OSError:
        return "The ROS router is not running: open a terminal in the ROS workspace and leave `pixi run zenoh` running (terminal A)"
    return None


class RosProcess:
    def __init__(self, script, arguments=(), messages=False, *, environment_overrides=None):
        manifest = Path(os.environ.get("FORKLIFT_NAV2_PIXI_WORKSPACE", r"C:\IsaacSim-ros_workspaces\jazzy_ws")) / "pixi.toml"
        pixi = shutil.which("pixi")
        if pixi is None or not manifest.is_file():
            raise ValueError("Set FORKLIFT_NAV2_PIXI_WORKSPACE to your existing Jazzy pixi workspace and add pixi to PATH")
        self.events = queue.Queue()
        environment = dict(os.environ, RCUTILS_LOGGING_USE_STDOUT="0", PYTHONUNBUFFERED="1",
                           PYTHONIOENCODING="utf-8")
        environment.setdefault("ZENOH_CONFIG_OVERRIDE", ZENOH_CLIENT)  # an operator's own setting wins
        if environment_overrides:
            environment.update(environment_overrides)
        for name in ("PYTHONPATH", "PYTHONHOME", "PYTHONEXE"):
            environment.pop(name, None)
        prefix = manifest.parent / ".pixi" / "envs" / "default"
        python = prefix / "python.exe"
        if Path(os.environ.get("CONDA_PREFIX", "")) == prefix and python.is_file():
            command = [str(python), "-u", str(script), *arguments]
        else:
            command = [pixi, "run", "--as-is", "--manifest-path", str(manifest),
                       "python", "-u", str(script), *arguments]
        self.messages = messages
        self.process, self.reader = None, None
        self._job = _ProcessJob()
        self._job_assigned = False
        try:
            self.process = subprocess.Popen(
                command,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace", bufsize=1, env=environment,
                creationflags=subprocess.CREATE_NO_WINDOW | 0x00000004,  # CREATE_SUSPENDED
            )
            self._job.assign(self.process.pid)
            self._job_assigned = True
            psutil.Process(self.process.pid).resume()
            self.reader = threading.Thread(target=self._read, daemon=True)
            self.reader.start()
        except BaseException:
            self.close()
            raise

    def _read(self):
        for line in self.process.stdout:
            try:
                event = json.loads(line) if self.messages else {"event": "log", "message": line.rstrip()}
                if not isinstance(event, dict) or "event" not in event:
                    event = {"event": "log", "message": line.rstrip()}
            except json.JSONDecodeError:
                event = {"event": "log", "message": line.rstrip()}
            self.events.put(event)
        self.events.put({"event": "exit", "code": self.process.wait()})

    def send(self, command, **values):
        if self.process.poll() is not None:
            raise RuntimeError("The ROS2 mission client is not running")
        self.process.stdin.write(json.dumps(dict(command=command, **values)) + "\n")
        self.process.stdin.flush()

    def close(self):
        if self.process is not None and not self._job_assigned and self.process.poll() is None:
            try:
                root = psutil.Process(self.process.pid)
                owned = [*root.children(recursive=True), root]
            except psutil.NoSuchProcess:
                owned = []
            for child in owned:
                try:
                    child.terminate()
                except psutil.NoSuchProcess:
                    continue
            _, alive = psutil.wait_procs(owned, timeout=3)
            for child in alive:
                try:
                    child.kill()
                except psutil.NoSuchProcess:
                    continue
        self._job.close()
        if self.process is not None:
            if self.process.poll() is None:
                self.process.wait(timeout=3)
            if self.reader is not None and self.reader.ident is not None:
                self.reader.join(timeout=3)
            self.process.stdin.close()
            self.process.stdout.close()
