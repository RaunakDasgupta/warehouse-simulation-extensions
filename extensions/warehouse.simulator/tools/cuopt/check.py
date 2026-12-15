"""W1.9 check: is the cuOpt server in WSL2 reachable from Windows, does it solve, and how much GPU memory is in use?
Standard library only. Run with Isaac open to record memory with both running:

    python check.py [--url http://localhost:5000] [--out C:\\evidence\\cuopt-01]
"""
import argparse
import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HEADERS = {"Content-Type": "application/json", "CLIENT-VERSION": "custom"}
# cuOpt's own quick-start problem: one vehicle at location 0, one task at location 1.
TINY = {"cost_matrix_data": {"data": {"0": [[0, 1], [1, 0]]}},
        "task_data": {"task_locations": [1], "demand": [[1]], "task_time_windows": [[0, 10]], "service_times": [1]},
        "fleet_data": {"vehicle_locations": [[0, 0]], "capacities": [[2]], "vehicle_time_windows": [[0, 20]]},
        "solver_config": {"time_limit": 2}}


def call(url, body=None, timeout=10):
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(url, data=data, headers=HEADERS, method="GET" if body is None else "POST")
    with urllib.request.urlopen(request, timeout=timeout) as reply:
        return reply.status, json.loads(reply.read() or b"{}")


def solve(base, problem, wait=60):
    """POST the problem, then poll its reqId until the answer arrives. Returns (solver_response, seconds)."""
    start = time.monotonic()
    _, posted = call(f"{base}/cuopt/request", problem)
    if "response" in posted:
        return posted["response"].get("solver_response", posted["response"]), time.monotonic() - start
    req_id = posted["reqId"]
    while time.monotonic() - start < wait:
        _, answer = call(f"{base}/cuopt/solution/{req_id}")
        if "response" in answer:
            return answer["response"].get("solver_response", answer["response"]), time.monotonic() - start
        time.sleep(0.2)
    raise TimeoutError(f"no answer for {req_id} after {wait} s")


def gpu_memory():
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.used,memory.total", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10).stdout.strip().splitlines()
    except (OSError, subprocess.TimeoutExpired) as error:
        return {"error": str(error)}
    gpus = []
    for line in out:
        name, used, total = (part.strip() for part in line.split(","))
        gpus.append({"name": name, "used_mib": int(used), "total_mib": int(total)})
    return {"gpus": gpus}


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://localhost:5000")
    parser.add_argument("--out", default="")
    args = parser.parse_args(argv)
    summary, problems = {"url": args.url}, []
    try:
        summary["health"] = call(f"{args.url}/cuopt/health")[1]
    except OSError as error:
        problems.append(f"health: {error}")
    if not problems:
        try:
            result, seconds = solve(args.url, TINY)
            summary["solve"] = {"status": result.get("status"), "cost": result.get("solution_cost"),
                                "vehicle_data": result.get("vehicle_data"), "round_trip_s": round(seconds, 2)}
            if result.get("status") != 0:
                problems.append(f"solve status {result.get('status')} (0 means solved)")
        except (OSError, KeyError, TimeoutError, ValueError) as error:
            problems.append(f"solve: {error}")
    summary["gpu_memory"] = gpu_memory()
    summary["problems"] = problems
    text = json.dumps(summary, indent=2)
    print(text)
    if args.out:
        Path(args.out).mkdir(parents=True, exist_ok=True)
        (Path(args.out) / "cuopt-check.json").write_text(text)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
