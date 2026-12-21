"""Values from the Simulator's parameter baseline (warehouse.simulator/config/parameters_v8.json) that the vehicles use."""
import json
from functools import lru_cache
from pathlib import Path

# shortcut: providers read the Simulator's file by path, since warehouse.simulator depends on them (no import back); RB.10 inverts the
# dependencies and this becomes an import of warehouse_simulator.contracts.parameters
FILE = Path(__file__).resolve().parents[2] / "warehouse.simulator" / "config" / "parameters_v8.json"

# today's `warehouse:role` -> the deck's robot class (the same pairs as sceneRole in warehouse.simulator/config/site_v8.json)
ROBOT_CLASS = {"pallet": "forklift_agv", "carton": "carton_amr", "trolley": "trolley_amr"}


@lru_cache(maxsize=1)
def values():
    return {r["name"]: r["baseline"] for r in json.loads(FILE.read_text(encoding="utf-8"))["parameters"]}


def robot_class(role):
    return ROBOT_CLASS[role]


def motion(role):
    """A role's cruise speed (unloaded, slide 16) and acceleration; loaded speed is applied per leg in the robot steps."""
    cls = robot_class(role)
    return {"speed": values()[f"motion.{cls}.speed_unloaded"], "accel": values()[f"motion.{cls}.acceleration"]}
