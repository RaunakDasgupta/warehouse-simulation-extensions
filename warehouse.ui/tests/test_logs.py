import importlib.util
import threading
from pathlib import Path

import pytest

PATH = Path(__file__).resolve().parents[1] / "warehouse_ui" / "logs.py"


@pytest.fixture
def logs():
    spec = importlib.util.spec_from_file_location("warehouse_ui_logs_under_test", PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


STALL = "[lifecycle_manager-6] [INFO] [1797000139.476090000] [amr_01.lifecycle_manager]: Waiting for service map_server/get_state..."


def test_discovery_stall_is_one_warning_with_a_hint_however_often_it_repeats(logs):
    for second in range(30):
        logs.report("AMR_01 Nav2", STALL.replace("139.476", f"{139 + 2 * second}.476"), now=second)
    [row] = logs.rows()
    assert row["level"] == "warning" and row["count"] == 30 and row["first"] == 0 and row["last"] == 29
    assert "map_server" in row["hint"] and "zenoh" in row["hint"]
    assert "1797000" not in row["message"]


def test_plain_stack_output_is_dropped_but_ros_warnings_and_errors_are_kept(logs):
    assert logs.report("AGV_01 Nav2", "[planner_server-2] [INFO] [1.0] [agv_01.planner_server]: Activating") is None
    assert logs.report("AGV_01 Nav2", "[controller_server-3] [ERROR] [2.0] [x]: something broke")["level"] == "error"
    assert logs.report("AGV_01 Nav2", "[map_server-1] [WARN] [3.0] [x]: odd map")["level"] == "warning"
    assert logs.counts() == {"warning": 1, "error": 1}


def test_explicit_level_and_known_problem_hints(logs):
    row = logs.report("warehouse.simulator", "Storefront unreachable: Connection refused", "error")
    assert "port 8001" in row["hint"]
    assert logs.report("x", "hello", "info") is None
    assert logs.rows(errors_only=True) == [row]


def test_newest_first_capped_and_clear(logs):
    for index in range(logs.MAX_ROWS + 5):
        logs.report("s", f"problem {index}", "warning")
    found = logs.rows()
    assert len(found) == logs.MAX_ROWS and found[0]["message"] == f"problem {logs.MAX_ROWS + 4}"
    before = logs.version()
    logs.clear()
    assert logs.rows() == [] and logs.version() > before


def test_carb_listener_keeps_warehouse_warnings_and_all_errors(logs):
    logs.carb_listener("omni.usd", 0, "f.py", 1, "info line")
    logs.carb_listener("omni.physx", 1, "f.py", 1, "some other warning")
    logs.carb_listener("warehouse.fms", 1, "f.py", 1, "[warehouse.fms] worker slow")
    logs.carb_listener("omni.kit.app", 2, "f.py", 1, "an Isaac error")
    assert sorted((r["source"], r["level"]) for r in logs.rows()) == [("omni.kit.app", "error"), ("warehouse.fms", "warning")]
    logs.carb_listener("bad")
    logs.carb_listener("bad")
    assert logs.rows()[0]["source"] == "warehouse.ui" and logs.rows()[0]["count"] == 2


def test_thread_safe(logs):
    threads = [threading.Thread(target=lambda: [logs.report("t", "same", "warning") for _ in range(500)]) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert logs.rows()[0]["count"] == 2000
