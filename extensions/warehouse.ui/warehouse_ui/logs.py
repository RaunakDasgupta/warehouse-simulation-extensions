"""Warnings and errors from every warehouse extension, for the Simulator's Logs tab. Plain Python, importable without Kit, safe to call
from any thread (Kit's log callback and the ROS reader threads call it too).

`report(source, text, level=None)`: level is "warning" or "error"; None means "decide from the text", which is how raw lines from the Nav2
stacks come in: Nav2/rclcpp `[WARN]`/`[ERROR]`/`[FATAL]` lines are kept, other lines are dropped unless a hint below knows them.
Repeats of the same message from the same source are folded into one row with a count. Known problems get a plain-language hint."""
import collections
import re
import threading
import time

MAX_ROWS = 300
LEVELS = ("warning", "error")

# (pattern, level when the line itself carries none, hint). The first match wins; {0}, {1} are the pattern's groups.
HINTS = (
    (r"Waiting for service (\S+)/get_state", "warning",
     "Nav2 cannot see {0} inside its own stack, so ROS discovery is failing. Check that `pixi run zenoh` is running and that "
     "Isaac, the stacks and the FMS workers all use RMW_IMPLEMENTATION=rmw_zenoh_cpp and the same ROS_DOMAIN_ID. On macOS this exact "
     "message appeared only when discovery was broken; heavy CPU load alone did not cause it (Windows not yet confirmed)."),
    (r"Transform data too old|extrapolation into the (?:past|future)|Timed out waiting for transform", "warning",
     "The map -> odom -> base_link transforms are stale or missing. The stacks publish map -> odom themselves; check that the scene is "
     "playing and the vehicle's odometry graph is publishing."),
    (r"ROS command timeout", "error",
     "The forklift stopped because no speed command came for 2 simulated seconds: the PC was too busy, or its ROS side lost contact. Look at "
     "it, then press Inspected: go on under Run & results > Disruptions."),
    (r"Robot is out of bounds of the costmap", "warning",
     "The vehicle's pose is outside the Nav2 map: wrong map, wrong spawn pose, or odometry not yet published."),
    (r"Failed to make progress", "warning",
     "Nav2's progress checker gave up: the vehicle did not move 0.1 m in 20 simulated seconds (blocked, or commands not reaching it)."),
    (r"(?:GridBased|planner).*fail|No valid path|failed to create plan|Goal .*(?:occupied|out of bounds)", "warning",
     "The planner found no path. Check that the goal port is free in the map and reachable for this vehicle's footprint and turning radius."),
    (r"costmap.*(?:not current|timed out|timeout)", "warning",
     "The costmap is not updating in time; on a slow scene raise costmap_update_timeout or check /clock."),
    (r"Connection refused|Max retries exceeded|\b503\b|WAREHOUSE_MISSION_TOKEN", "error",
     "The storefront API is not reachable or not configured: start it on port 8001 and set WAREHOUSE_MISSION_TOKEN in the environment "
     "Isaac starts from (the same value as the backend .env)."),
    (r"\b401\b|Unauthorized", "error",
     "The storefront rejected the mission token: WAREHOUSE_MISSION_TOKEN differs between Isaac and the backend .env."),
)
_COMPILED = tuple((re.compile(pattern, re.IGNORECASE), level, hint) for pattern, level, hint in HINTS)
_NOISE = re.compile(r"\[\d{9,}\.\d+\]|\x1b\[[0-9;]*m")  # ROS timestamps and terminal colours, so repeats fold together
_LINE_LEVEL = re.compile(r"\[(WARN|WARNING|ERROR|FATAL)\]")

_lock = threading.Lock()
_rows = collections.OrderedDict()  # (source, message) -> row
_version = 0


def _hint(text):
    for pattern, level, hint in _COMPILED:
        match = pattern.search(text)
        if match:
            return level, hint.format(*match.groups())
    return None, ""


def report(source, text, level=None, now=None):
    """Record one warning or error. Returns the row, or None when the text is not worth showing."""
    global _version
    message = " ".join(_NOISE.sub("", str(text)).split())[:400]
    if not message:
        return None
    default, hint = _hint(message)
    if level is None:
        found = _LINE_LEVEL.search(message)
        level = ("warning" if found.group(1).startswith("WARN") else "error") if found else default
    if level not in LEVELS:
        return None
    key = (str(source), message)
    stamp = time.time() if now is None else now
    with _lock:
        row = _rows.pop(key, None)
        if row is None:
            row = {"source": str(source), "level": level, "message": message, "hint": hint, "count": 0, "first": stamp}
        row["count"] += 1
        row["last"] = stamp
        _rows[key] = row  # newest last
        while len(_rows) > MAX_ROWS:
            _rows.popitem(last=False)
        _version += 1
        return row


def rows(errors_only=False):
    """Newest first."""
    with _lock:
        found = [dict(row) for row in reversed(_rows.values())]
    return [row for row in found if row["level"] == "error"] if errors_only else found


def counts():
    with _lock:
        values = list(_rows.values())
    return {level: sum(1 for row in values if row["level"] == level) for level in LEVELS}


def version():
    """Changes whenever a row is added or updated, so a page redraws only when it must."""
    return _version


def clear():
    global _version
    with _lock:
        _rows.clear()
        _version += 1


def carb_listener(*args):
    """Kit log callback: (source, level, filename, line, message) with carb levels WARN=1, ERROR=2, FATAL=3. Keeps warehouse sources and
    any error. Never logs itself (that would recurse)."""
    try:
        source, level, message = str(args[0]), int(args[1]), str(args[-1])
    except (IndexError, TypeError, ValueError):
        # shortcut: the callback shape is assumed from Kit 105-era docs; if Isaac 6 differs, say so once instead of dropping logs silently
        report("warehouse.ui", f"Kit log callback has an unexpected shape, Kit warnings are not collected: {args!r}"[:300], "warning")
        return
    if level < 1:
        return
    ours = source.startswith(("warehouse", "forklift_nav2")) or "[warehouse." in message
    if ours or level >= 2:
        report(source, message, "error" if level >= 2 else "warning")
