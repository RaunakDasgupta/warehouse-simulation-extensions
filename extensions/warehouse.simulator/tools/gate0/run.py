"""Reproduce the two isolated Gate 0 checks against one immutable input manifest."""

import os
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import sys

from baseline import ROOT


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True, help="New evidence directory")
    args = parser.parse_args()
    manifest = args.baseline.resolve(strict=True)
    directory = args.output.resolve()
    directory.mkdir(exist_ok=False)
    tools = Path(__file__).resolve().parent
    verify = [sys.executable, "-B", tools / "baseline.py", "--verify", manifest]
    api = directory / "gate0-storefront.json"
    wheel = directory / "gate0-wheel.json"
    report = {"startedUtc": datetime.now(timezone.utc).isoformat(),
              "baselineSha256": hashlib.sha256(manifest.read_bytes()).hexdigest(),
              "technicalResult": "not passed", "ownerSignoff": "pending", "checks": {}}
    checks = [
        ("inputsBefore", verify, None, ()),
        ("storefront", [str(Path(os.environ.get("STOREFRONT_BACKEND") or tools.parents[3] / "storefront" / "backend") / "venv" / "Scripts" / "python.exe"),
                        "-B", tools / "storefront_probe.py",
                        "--evidence", api], api, ("passed", "database_absent", "listener_closed", "workdir_absent")),
        ("bridgeAndWheel", [sys.executable, "-B", tools / "wheel_guard.py", wheel], wheel, ("verified",)),
        ("inputsAfter", verify, None, ()),
    ]
    try:
        for name, command, path, required in checks:
            report["checks"][name] = "not passed"
            subprocess.run(command, cwd=ROOT, check=True)
            if path:
                evidence = json.loads(path.read_text(encoding="utf-8-sig"))
                if not all(evidence.get(key) is True for key in required):
                    raise ValueError(f"Incomplete {name} evidence: inspect {path.name}")
            report["checks"][name] = "passed"
        report["technicalResult"] = "passed"
    finally:
        report["finishedUtc"] = datetime.now(timezone.utc).isoformat()
        (directory / "summary.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
