"""The dry run's key evidence on one screen, from DIR/dryrun.jsonl and DIR/isaac.log: timing, stacks, how far each vehicle drove, job
changes, gate refusals, failures with their last Nav2 lines, the cmd_vel probe and Zenoh/AMR log lines. Plain Python, no Isaac.

    python brief.py C:\\evidence\\dry-01            (run.py also writes it to DIR\\brief.txt after every run)
"""

import json
import math
import sys
import textwrap
from pathlib import Path

WIDTH = 190
PAGE_WIDTH, PAGE_LINES = 160, 45  # photographed from the workstation screen: one page per photo, nothing cut off at the right


def cut(text, width=WIDTH):
    text = " ".join(str(text).split())
    return text if len(text) <= width else text[:width - 3] + "..."


def brief(folder):
    folder = Path(folder)
    if folder.is_file():
        folder = folder.parent
    records = []
    log_file = folder / "dryrun.jsonl"  # missing when Isaac stopped before the driver started: run.py and isaac.log still say why
    for line in (log_file.read_text(encoding="utf-8", errors="replace") if log_file.exists() else "").splitlines():
        try:
            records.append(json.loads(line))
        except ValueError:
            pass  # a run stopped mid-write leaves half a line
    ticks = [r for r in records if r.get("kind") == "tick"]
    first = {r["kind"]: r["t"] for r in reversed(records)}
    out = []
    say = out.append

    summary = next((r for r in reversed(records) if r.get("kind") == "summary"), None)
    if summary:
        say(f"RUN {summary['seconds']} s wall | RTF {summary['rtf']} | finished {summary['finished']} | step {summary['max_step']}"
            f" (drive {summary['drive_step']}) | stall frames {summary['stall_frames']} | slowest frame {summary['slowest_frame']} s"
            + (f" at {summary['slowest_frame_at']}" if summary.get("slowest_frame_at") is not None else "")
            + f" | collision risks {summary['collision_risks']}")
    else:
        say(f"RUN no summary: the run stopped early; last record at {records[-1]['t'] if records else '?'} s")
        if (folder / "stopped.txt").exists():
            say("  run.py: " + cut((folder / "stopped.txt").read_text(encoding="utf-8", errors="replace"), 180))
    if (folder / "power.txt").exists():  # written by run.py when Windows ran on battery
        for line in (folder / "power.txt").read_text(encoding="utf-8", errors="replace").splitlines():
            say("  " + cut(line, 180))
    say("PHASES " + ", ".join(f"{kind} {first[kind]}" for kind in ("stage_loaded", "initialized", "started") if kind in first)
        + (f", last tick {ticks[-1]['t']} (sim {ticks[-1]['sim_time']})" if ticks else ""))
    for r in records:
        if r.get("kind") in ("note", "error", "initialize_retry", "warehouse_work"):
            say(f"  {r['kind'].upper()} {r['t']}: " + cut(r.get("message") or r.get("trace") or r.get("error")
                or {k: v for k, v in r.items() if k not in ("t", "kind")}, 170))

    # stack state changes, per vehicle in one line
    seen, changes = {}, {}
    for tick in ticks:
        for vehicle, state in (tick.get("stacks") or {}).items():
            if seen.get(vehicle) != state:
                seen[vehicle] = state
                changes.setdefault(vehicle, []).append(f"{cut(state, 70)}@{tick['t']}")
    say("STACKS")
    for vehicle in sorted(changes):
        say(f"  {vehicle}: " + " > ".join(changes[vehicle]))

    # distance driven and where each vehicle ended
    say("VEHICLES (metres driven from ~5 s samples; last job)")
    vehicles = sorted({v for tick in ticks for v in (tick.get("poses") or {})})
    for vehicle in vehicles:
        poses = [tick["poses"][vehicle] for tick in ticks if vehicle in (tick.get("poses") or {})]
        moved = sum(math.dist(a, b) for a, b in zip(poses, poses[1:]))
        job = ticks[-1].get("jobs", {}).get(vehicle)
        drive = [abs(tick["amr_drive"][vehicle][0]) for tick in ticks if vehicle in (tick.get("amr_drive") or {})]
        twist = f" | max twist received {max(drive):.2f} m/s" if drive else ""
        say(f"  {vehicle}: {moved:.1f} m  ({poses[0][0]:.1f},{poses[0][1]:.1f}) > ({poses[-1][0]:.1f},{poses[-1][1]:.1f}){twist}"
            + (f" | {job[0]} {job[1]}: {cut(job[4], 80)}" if job else " | no job"))
        # Run 11: AMR_01 moved 0.7 m while it waited, and the grant check interlocked the fleet. Moving outside a granted drive means a
        # stale drive command (shown here) or physics pushing the chassis.
        still = [(a, b) for a, b in zip(ticks, ticks[1:]) if vehicle in a.get("poses", {}) and vehicle in b.get("poses", {})
                 and (a.get("jobs", {}).get(vehicle) or ["none"])[0] != "Moving" and (b.get("jobs", {}).get(vehicle) or ["none"])[0] != "Moving"]
        drift = [(math.dist(a["poses"][vehicle], b["poses"][vehicle]), a, b) for a, b in still]
        if sum(d for d, _, _ in drift) > 0.2:
            step, a, b = max(drift, key=lambda item: item[0])
            command = (b.get("amr_drive") or {}).get(vehicle) or ((b.get("gates") or {}).get(vehicle) or [None, None])[1]
            say(f"    moved {sum(d for d, _, _ in drift):.2f} m while not driving; most {step:.2f} m in {a['t']}-{b['t']}"
                f" ({(b.get('jobs', {}).get(vehicle) or ['no job'])[0]}), drive command then {command}")
            if (b.get("amr_spin") or {}).get(vehicle) is not None:  # wheels rolling (~distance / 0.14 m rad) or sliding (~0)
                say(f"      wheels turned {b['amr_spin'][vehicle]} rad in that step ({step / 0.14:.1f} rad if rolling)")
            yaw = (a.get("yaw") or {}).get(vehicle)
            if yaw is not None and step > 0:  # which way it slid against where it faces: along the heading or sideways
                dx, dy = b["poses"][vehicle][0] - a["poses"][vehicle][0], b["poses"][vehicle][1] - a["poses"][vehicle][1]
                say(f"      that step went {math.degrees(math.remainder(math.atan2(dy, dx) - math.radians(yaw), math.tau)):+.0f} deg from its heading ({yaw:.0f} deg;"
                    " 0 forwards, 180 backwards, 90 sideways)")

    # gate refusals, rejections and timeouts (a forklift whose gate ends disarmed interlocks the fleet)
    events, armed = {}, {}
    for tick in ticks:
        for vehicle, gate in (tick.get("gates") or {}).items():
            armed[vehicle] = gate[0]
            for event in gate[2]:
                if isinstance(event[0], str):
                    events.setdefault(vehicle, {})[tuple(map(str, event))] = event
    if events or not all(armed.values()):
        say("GATES")
        for vehicle in sorted(armed):
            kinds = list(events.get(vehicle, {}).values())
            counts = {k: sum(1 for e in kinds if e[0] == k) for k in ("refused", "rejected", "timeout")}
            if kinds or not armed[vehicle]:
                say(f"  {vehicle}: {'armed' if armed[vehicle] else 'DISARMED'} | " + ", ".join(f"{k} {n}" for k, n in counts.items() if n)
                    + (" | last: " + "; ".join(cut(" ".join(map(str, e)), 70) for e in kinds[-3:]) if kinds else ""))

    jobs = [r for r in records if r.get("kind") == "job"]
    say(f"JOB CHANGES ({len(jobs)}, last 15)")
    for r in jobs[-15:]:
        say(f"  {r['t']} {r['vehicle']} {r['state']} {r['load']}#{r['index']}: {cut(r['detail'], 120)}")

    reasons = set()
    for r in records:
        if r.get("kind") == "failure":
            say(f"FAILURE {r['t']} {r['vehicle']} {r['state']}: {cut(r['detail'], 140)}")
            if r["detail"] not in reasons:  # one interlock fails every job with the same reason: its Nav2 lines once
                reasons.add(r["detail"])
                for line in (r.get("trail") or [])[-4:]:
                    say("    worker: " + cut(line, 170))
                for line in (r.get("stack_log") or [])[-3:]:
                    say("    " + cut(line, 180))
        elif r.get("kind") == "collision_risk":
            say(f"COLLISION RISK {r['t']}: {r.get('vehicles') or r.get('vehicle')} {r.get('reason', '')}")
    if summary and summary.get("problems"):
        say("PROBLEMS " + "; ".join(" ".join(map(str, p)) for p in summary["problems"]))

    if ticks:
        last = ticks[-1]
        say("END queue " + cut(json.dumps(last.get("queue")), 120) + " | notes " + cut(json.dumps(last.get("notes")), 160))
        say("    auto: " + cut(last.get("auto", ""), 120) + " | status: " + cut(last.get("status", ""), 140))

    for r in records:
        if r.get("kind") == "probe":
            for line in str(r.get("output", "")).splitlines():
                try:
                    sample = json.loads(line)
                except ValueError:
                    continue
                if "cmd_vel" in sample:
                    say(f"PROBE {r['label']} t={sample.get('t')}: cmd_vel [msgs, max gap s, s since last] {json.dumps(sample['cmd_vel'])}"
                        f" | services ready s {json.dumps(sample.get('services_ready'))}")

    floors = [r for r in records if r.get("kind") == "floor"]
    def on_floor(x):
        return isinstance(x, list) and isinstance(x[1], list) and x[1] and "Refrence_plane" in str(x[1][0]) and abs(x[0] - x[1][0][1]) < 0.05
    odd = [(r["label"], {v: x for v, x in r["vehicles"].items() if not on_floor(x)}) for r in floors]
    if floors and not any(rows for _, rows in odd):  # chassis height and the colliders under each vehicle: one line when all is well
        say("FLOOR ok: every vehicle on /World/Refrence_plane at Start and at the end")
    for label, rows in odd:
        if rows:
            say(f"FLOOR {label}: " + "; ".join(f"{v} {json.dumps(x)}" for v, x in rows.items()))

    if summary and summary.get("amr_frame_jump"):  # above 0.067 m in one frame no AMR drives: a teleport or solver kick
        say("AMR largest one-frame move [m, at t]: " + json.dumps(summary["amr_frame_jump"]))
    for r in records:  # why parked AMRs slide: wheel gaps to the floor (mm), and for the first AMR the friction, drives and masses
        if r.get("kind") == "amr_physics":
            rows = r["vehicles"]
            say(f"AMR PHYSICS {r['label']} wheel gap mm (radius m): " + cut("; ".join(
                f"{v} " + (" ".join(f"{w.replace('_wheel', '').replace('wheel_', '')} {g[0]} ({g[1]})" for w, g in x["wheels"].items())
                           if isinstance(x, dict) else str(x)) for v, x in rows.items()), 400))
            first = next((x for x in rows.values() if isinstance(x, dict)), None)
            if first and r["label"] == "after Start":
                say("  friction " + json.dumps({w: g[2] for w, g in first["wheels"].items()}))
                say("  joints [type, stiffness, damping, max force, joint friction] " + json.dumps(first["joints"]))
                say("  mass kg " + json.dumps(first["mass"]))

    log = folder / "isaac.log"
    if log.exists():
        lines = log.read_text(encoding="utf-8", errors="replace").splitlines()
        peers = sum("scouted peer" in line for line in lines)
        say(f"ISAAC LOG {len(lines)} lines | Zenoh 'scouted peer' warnings {peers}")
        for line in [line for line in lines if "warehouse look" in line][:5]:
            say("  " + cut(line[line.find("/World"):], 200))  # from the vehicle on: the commissioning timings end the line
        if not summary:  # the run stopped early: Isaac's own last errors and any crash report say why (run 13 crashed at 394 s)
            crash = [line for line in lines if any(k in line for k in ("crash", "Crash", "Fatal", "fatal", "access violation",
                                                                       "Segmentation", "Unhandled exception", "[Error]"))]
            say(f"  last {min(8, len(crash))} of {len(crash)} error/crash lines:" if crash else "  no error or crash lines; last lines:")
            for line in (crash or lines)[-8:]:
                say("    " + cut(line, 200))
    return paged(verdict(records, ticks, summary) + out)


def verdict(records, ticks, summary):
    """The first page in brief: pass or fail, the first problem, where every load ended and what each vehicle did."""
    problems = (summary or {}).get("problems") or [[r["vehicle"], r["state"], r.get("detail", "")] for r in records if r.get("kind") == "failure"]
    lines = ["VERDICT " + ("PASS" if summary and summary.get("finished") and not problems else "FAIL")
             + ("" if summary else " (run stopped early, no summary)" if records else
                " (the dry-run driver never started: Isaac stopped before it; why is under run.py and ISAAC LOG below)")
             + (" | first problem: " + " ".join(map(str, problems[0])) if problems else "")]
    last = ticks[-1] if ticks else {}
    if summary and not summary.get("finished") and not problems:  # nothing failed: the run ran out of time (run.py --minutes)
        left = [f"{k} {v[0]}" + (f" at {v[1]}" if v[1] else "") for k, v in (last.get("loads") or {}).items() if v[0] != "at_shipping"]
        left += [f"{k} {v}" for k, v in (last.get("transports") or {}).items() if v in ("requested", "waiting")]
        lines[0] += " | time limit reached, nothing failed; work left: " + (", ".join(left) or "none")
    loads = "; ".join(f"{k} {v[0]}" + (f" at {v[1]}" if v[1] else "") for k, v in (last.get("loads") or {}).items())
    moves = "; ".join(f"{k} {v}" for k, v in (last.get("transports") or {}).items())
    lines.append(f"  loads: {loads or 'none'} | transports: {moves or 'none'}")
    jobs = [r for r in records if r.get("kind") == "job"]
    for vehicle in sorted({v for t in ticks for v in (t.get("poses") or {})}):
        mine = [r for r in jobs if r["vehicle"] == vehicle]
        done = sorted({r["load"] for r in mine if r["state"] == "Delivered to approach" and not str(r["load"]).startswith("YIELD_")})
        poses = [t["poses"][vehicle] for t in ticks if vehicle in (t.get("poses") or {})]
        metres = sum(math.dist(a, b) for a, b in zip(poses, poses[1:]))
        end = (last.get("jobs") or {}).get(vehicle)
        work = {r["load"] for r in mine if not str(r["load"]).startswith("YIELD_")}
        aside = sum(1 for r in mine if str(r["load"]).startswith("YIELD_") and r["state"] == "Delivered to approach")
        lines.append(f"  {vehicle}: {len(work)} jobs, done {', '.join(done) or 'none'}" + (f", stepped aside {aside}x" if aside else "")
                     + f" | {metres:.0f} m | last: " + (f"{end[0]} {end[1]}" if end else "no job"))
    return lines + [""]


def paged(lines):
    """Wrap long lines (indented continuation) and number the pages, so each photo of the screen holds one whole page."""
    wrapped = []
    for line in lines:
        indent = " " * min(len(line) - len(line.lstrip()) + 4, 20)
        wrapped += textwrap.wrap(line, PAGE_WIDTH, subsequent_indent=indent, break_on_hyphens=False, drop_whitespace=False) or [""]
    pages = [wrapped[k:k + PAGE_LINES] for k in range(0, len(wrapped), PAGE_LINES)] or [[]]
    out = []
    for number, page in enumerate(pages, 1):
        out += [f"===== page {number}/{len(pages)} " + "=" * 40] + page
    return "\n".join(out)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]  # the Windows console defaults to a code page
    print(brief(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).parent))
