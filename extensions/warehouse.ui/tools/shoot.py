"""Start one Kit with the warehouse extensions, run a script that saves a screenshot and quits, and always clean up.

    python shoot.py SCRIPT SHOT [--width 1200] [--height 920] [--timeout 150]

The script receives the output path in the GALLERY_SHOT environment variable. Uses the system Python; no PowerShell policy change.
"""
import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

KIT = Path(r"C:\isaacsim\kit\kit.exe")
EXTS = Path(__file__).resolve().parents[2]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("script", type=Path)
    parser.add_argument("shot", type=Path)
    parser.add_argument("--width", type=int, default=1200)
    parser.add_argument("--height", type=int, default=920)
    parser.add_argument("--timeout", type=int, default=150, help="hard limit in seconds")
    parser.add_argument("--idle", type=int, default=30, help="stop Kit when the capture script's heartbeat is older than this many seconds")
    parser.add_argument("--startup", type=int, default=60, help="stop Kit when no heartbeat appears this many seconds after launch")
    parser.add_argument("--enable", action="append", default=[])
    parser.add_argument("--kit-arg", action="append", default=[])
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()
    scratch = Path(tempfile.gettempdir()) / ("warehouse_ui_shot_" + uuid.uuid4().hex[:8])
    scratch.mkdir()
    command = [str(KIT), r"C:\isaacsim\kit\apps\omni.app.empty.kit", "--portable", "--portable-root", str(scratch / "portable"),
               "--ext-folder", r"C:\isaacsim\extscache", "--ext-folder", r"C:\isaacsim\exts", "--ext-folder", str(EXTS),
               "--enable", "omni.kit.uiapp", "--enable", "omni.kit.renderer.capture", "--enable", "omni.usd", "--enable", "omni.timeline",
               "--enable", "warehouse.ui", "--/app/extensions/registryEnabled=false",
               f"--/app/window/width={args.width}", f"--/app/window/height={args.height}", "--/app/window/x=0", "--/app/window/y=0",
               "--exec", str(args.script.resolve())]
    for name in args.enable:
        command += ["--enable", name]
    command += args.kit_arg
    env = dict(os.environ, GALLERY_SHOT=str(args.shot.resolve()))
    args.shot.parent.mkdir(parents=True, exist_ok=True)
    out, err = scratch / "out.log", scratch / "err.log"
    heartbeat = scratch / "heartbeat"
    env["SHOT_HEARTBEAT"] = str(heartbeat)
    with open(out, "w") as o, open(err, "w") as e:
        process = subprocess.Popen(command, cwd=r"C:\isaacsim", stdout=o, stderr=e, env=env)
        started = time.monotonic()
        try:
            while process.poll() is None:
                time.sleep(1)
                now = time.monotonic()
                if now - started > args.timeout:
                    print(f"TIMEOUT after {args.timeout} s")
                    break
                # Log growth proves nothing (a loading scene spams errors); the capture script touches a heartbeat file instead.
                if heartbeat.exists():
                    if time.time() - heartbeat.stat().st_mtime > args.idle:
                        print(f"IDLE: the capture script made no progress for {args.idle} s, stopping Kit")
                        break
                elif now - started > args.startup:
                    print(f"IDLE: no heartbeat {args.startup} s after launch, stopping Kit")
                    break
        finally:
            if process.poll() is None:
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True)  # the whole tree, by PID
                process.wait()
    for log in (out, err):
        lines = log.read_text(errors="replace").splitlines()
        if not args.shot.exists() or args.verbose:
            problems = [line for line in lines if "[Error]" in line or "[Fatal]" in line or "Failed to" in line]
            print("\n".join(line[:260] for line in problems[:25]))
        if args.verbose:
            print("\n".join(line[:200] for line in lines if "DBG" in line))
        for index, line in enumerate(lines):
            if "Traceback" in line:
                print("\n".join(text[:260] for text in lines[index:index + 14]))
            elif any(word in line for word in ("ModuleNotFound", "SyntaxError")):
                print(line[:300])
    shutil.rmtree(scratch, ignore_errors=True)
    print("shot saved:" if args.shot.exists() else "no screenshot written:", args.shot)
    return 0 if args.shot.exists() else 1


if __name__ == "__main__":
    sys.exit(main())
