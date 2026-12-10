import json
import os
from pathlib import Path

RUN = Path(os.environ["WHEEL_RUN"])
NONCE = os.environ["WHEEL_NONCE"]
if RUN.name != "wheel-run-" + NONCE or RUN.parent != Path(__file__).resolve().parent:
    raise RuntimeError("Start this worker only through wheel_probe.ps1")
TOPIC = "/wheel_" + NONCE + "/cmd_vel"


def save(label, **values):
    p = RUN / (label + ".part")
    p.write_text(json.dumps(values, allow_nan=False), encoding="utf-8")
    p.replace(RUN / (label + ".json"))
