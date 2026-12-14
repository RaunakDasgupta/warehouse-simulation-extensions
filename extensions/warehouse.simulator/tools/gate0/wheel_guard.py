"""Windows supervisor. Create suspended children inside a kill-on-close Job before resuming."""
import ctypes
from ctypes import wintypes as W
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import time
import traceback

import psutil

HERE = Path(__file__).resolve().parent
ISAAC = Path(r"C:\isaacsim")
WS = Path(r"C:\IsaacSim-ros_workspaces\jazzy_ws")
K = ctypes.WinDLL("kernel32", use_last_error=True)
K.CreateJobObjectW.argtypes = [W.LPVOID, W.LPCWSTR]
K.CreateJobObjectW.restype = W.HANDLE
K.SetInformationJobObject.argtypes = [W.HANDLE, W.INT, W.LPVOID, W.DWORD]
K.AssignProcessToJobObject.argtypes = [W.HANDLE, W.HANDLE]
K.CloseHandle.argtypes = [W.HANDLE]


class Performance(ctypes.Structure):
    _fields_ = [("cb", W.DWORD), *[(name, ctypes.c_size_t) for name in
                ("commit", "limit", "peak", "physical", "available", "cache", "kernel",
                 "paged", "nonpaged", "page_size")], ("counts", W.DWORD * 3)]


def commit_free():
    info = Performance()
    if not ctypes.windll.psapi.GetPerformanceInfo(ctypes.byref(info), ctypes.sizeof(info)):
        raise OSError("Windows commit counters unavailable")
    return int((info.limit - info.commit) * info.page_size / 1048576)


class Limits(ctypes.Structure):
    _fields_ = [("times", ctypes.c_longlong * 2), ("flags", W.DWORD),
                ("sizes", ctypes.c_size_t * 2), ("active", W.DWORD),
                ("affinity", ctypes.c_size_t), ("priority", W.DWORD), ("sched", W.DWORD)]


class Extended(ctypes.Structure):
    _fields_ = [("basic", Limits), ("io", ctypes.c_ulonglong * 6), ("mem", ctypes.c_size_t * 4)]


def main(evidence):
    evidence = Path(evidence).resolve()
    if evidence.name != "gate0-wheel.json" or not evidence.parent.is_dir():
        raise ValueError("Provide the existing session files directory and filename gate0-wheel.json")
    nonce = secrets.token_hex(8)
    work = HERE / ("wheel-run-" + nonce)
    work.mkdir()
    profile = str(HERE / "wheel_loopback.xml")
    env = {k: v for k, v in os.environ.items() if not k.startswith(
        ("ROS_", "RMW_", "FASTRTPS_", "FASTDDS_", "CYCLONEDDS_", "PYTHON", "AMENT_", "KIT_"))}
    domain = str(40 + secrets.randbelow(60))
    env.update(WHEEL_RUN=str(work), WHEEL_NONCE=nonce, PYTHONDONTWRITEBYTECODE="1",
               ROS_DOMAIN_ID=domain, ROS_LOCALHOST_ONLY="1", RMW_IMPLEMENTATION="rmw_fastrtps_cpp",
               FASTDDS_DEFAULT_PROFILES_FILE=profile, FASTRTPS_DEFAULT_PROFILES_FILE=profile,
               ROS_LOG_DIR=str(work / "roslogs"))
    report = dict(utc=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), domain=int(domain),
                  fixture="masked fleet AGV_01 only, anonymous fixture floor at wheel contact height",
                  command=f'python -B ".\\warehouse.simulator\\tools\\gate0\\wheel_guard.py" "{evidence}"',
                  logs={}, verified=False, resource_order=["physical RAM", "GPU memory", "system commit"],
                  start_guard_MiB=[6144, 4096, 6144], stop_guard_MiB=[3072, 2048, 2560])
    handles, children = [], []
    job = K.CreateJobObjectW(None, None)
    limits = Extended()
    limits.basic.flags = 0x2000

    def launch(label, cmd, child_env):
        log = evidence.with_name("wheel-" + nonce + "-" + label + ".log")
        stream = log.open("xb")
        handles.append(stream)
        report["logs"][label] = str(log)
        p = subprocess.Popen(cmd, cwd=work, env=child_env, stdout=stream, stderr=subprocess.STDOUT,
                             creationflags=4, stdin=subprocess.DEVNULL)
        try:
            if not K.AssignProcessToJobObject(job, int(p._handle)):
                raise ctypes.WinError(ctypes.get_last_error())
            children.append(p)
            psutil.Process(p.pid).resume()
        except BaseException:
            p.kill()
            p.wait(5)
            raise
        return p

    def resources(start=False):
        output = subprocess.check_output(["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
                                         text=True, timeout=4)
        pair = [int(psutil.virtual_memory().available / 1048576), int(output.strip()), commit_free()]
        report.setdefault("initial_free_MiB", pair)
        report["minimum_free_MiB"] = list(map(min, pair, report.get("minimum_free_MiB", pair)))
        if any(v < limit for v, limit in zip(pair, report["start_guard_MiB" if start else "stop_guard_MiB"])):
            raise RuntimeError(f"resource guard: free RAM/VRAM/commit MiB {pair}")

    try:
        if not job or not K.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
            raise ctypes.WinError(ctypes.get_last_error())
        resources(True)
        prefix = WS / r".pixi\envs\default"
        re = dict(env, AMENT_PREFIX_PATH=str(prefix / "Library"), ROS_DISTRO="jazzy")
        re["PATH"] = str(prefix / r"Library\bin") + ";" + str(prefix) + ";" + env["PATH"]
        ros = launch("ros", [str(prefix / "python.exe"), "-Bu", str(HERE / "wheel_ros.py")], re)
        kit = None
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            resources()
            if any(os.path.getsize(p) > 16 * 1024**2 for p in report["logs"].values()):
                raise RuntimeError("log budget exceeded")
            if ros.poll() is not None and not (work / "ros.json").exists():
                raise RuntimeError("ROS worker exited before measurements; see ROS log")
            if not kit and (work / "empty.json").exists():
                resources(True)
                ke = dict(env, CARB_APP_PATH=str(ISAAC / "kit"), EXP_PATH=str(ISAAC / "apps"),
                          ISAAC_PATH=str(ISAAC), PYTHONPATH=str(ISAAC / "site"), ROS_DISTRO="jazzy")
                ke["PATH"] = str(ISAAC / r"exts\isaacsim.ros2.core\jazzy\lib") + ";" + env["PATH"]
                kit = launch("kit", [str(ISAAC / r"kit\python\kit.exe"), "-Bu", str(HERE / "wheel_kit.py"),
                                     "--portable-root", str(work / "portable")], ke)
            if kit and kit.poll() is not None:
                if not (work / "kit.json").exists():
                    raise RuntimeError(f"Kit exited {kit.returncode} before measurements; see Kit log")
                result = json.loads((work / "kit.json").read_bytes())
                if "error" in result:
                    raise RuntimeError(result["error"])
                if (work / "ros.json").exists():
                    break
            time.sleep(.45)
        else:
            raise TimeoutError("180 s wall-time budget expired")
    except Exception as exc:
        report["blocker"] = str(exc)
        traceback.print_exc()
    finally:
        if job:
            K.CloseHandle(job)
        for child in children:
            child.wait(10)
        for stream in handles:
            stream.close()
        for label in ("empty", "fixture", "baseline", "pulse", "kit", "ros"):
            p = work / (label + ".json")
            if p.exists():
                report[label] = json.loads(p.read_bytes())
        report["pulse_authorized"] = "pulse" in report
        report["verified"] = (not report.get("blocker") and report["pulse_authorized"]
                              and all(report.get(k, {}).get("passed") is True for k in ("kit", "ros")))
        if not report["verified"]:
            report.setdefault("blocker", "measurements did not meet wheel and odom/TF acceptance")
        try:
            shutil.rmtree(work)
        except OSError as exc:
            report["cleanup_error"] = str(exc)
            report["verified"] = False
            report["blocker"] = "private scratch cleanup incomplete"
        report["scratch_removed"] = not work.exists()
        evidence.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(json.dumps(report, indent=2))
    return 0 if report["verified"] else 1


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: python -B wheel_guard.py <existing-session-files-directory>\\gate0-wheel.json")
    sys.exit(main(sys.argv[1]))
