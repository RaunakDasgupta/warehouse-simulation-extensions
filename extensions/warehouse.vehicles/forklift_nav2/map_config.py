"""Commissioned scene identities shared by GUI and offline map generation."""

import math


FORKLIFT_PRIM = "/World/Forklift_B01_PR_V_NVD_01"
FLOOR_PRIM = "/World/Refrence_plane"
CHARGER_PRIM = "/World/sm_Forklift_charger_a01_01"
LANDMARKS = {
    "charger": CHARGER_PRIM,
    "h2": FLOOR_PRIM,
    "z02": "/World/ASRS_scene/conveyers",
    "z03": "/World/Sortingconveyor_subassembly/Sorting_Assembly/Conveyors_Pallets",
}
PICKUP_TARGETS = {
    "z03": (
        "/World/Sortingconveyor_subassembly/Sorting_Assembly/Conveyors_Pallets/Conveyor_Pallets/Conveyor_Pellet_New_15",
        "/World/Sortingconveyor_subassembly/Sorting_Assembly/Conveyors_Pallets/Conveyor_Pallets/Conveyor_Pellet_New_15/Pallet_Base_001/Pallet_Base_001",
    ),
}
Z03_COINCIDENT_CONVEYOR = (
    "/World/Sortingconveyor_subassembly/Sorting_Assembly/Conveyors_Pallets/"
    "Conveyor_Pallets/Conveyor_Pellet_New_22"
)
DOCK_TARGETS = {
    "z02": ("/World/ASRS_scene/conveyers/Conveyor_Pellet_New_05", math.pi / 2),
    "z03": (PICKUP_TARGETS["z03"][0], math.pi),
}


def semantic_map_targets(stage, charger_prim=CHARGER_PRIM):
    component, pallet = PICKUP_TARGETS["z03"]
    selection = [pallet]
    if stage and stage.GetPrimAtPath(Z03_COINCIDENT_CONVEYOR):
        selection = {"protected": [pallet], "coincident": [Z03_COINCIDENT_CONVEYOR]}
    return {"z02": None, "z03": {component: selection}, "charger": {charger_prim: []}}


def map_config_for_stage(stage):
    def find_path(label, candidates):
        for path in candidates:
            if stage.GetPrimAtPath(path):
                return path
        raise ValueError(f"Collected scene is missing a supported {label} prim: {', '.join(candidates)}")

    robot = find_path("forklift", (
        FORKLIFT_PRIM,
        "/World/Forklift/Forklift_B01_PR_V_NVD_01",
        "/World/Forklift",
    ))
    floor = find_path("floor", (FLOOR_PRIM,))
    charger = find_path("charger", (CHARGER_PRIM, "/World/Forklift_charger"))
    landmarks = dict(LANDMARKS)
    landmarks["charger"] = charger
    targets = semantic_map_targets(stage, charger)
    return robot, floor, landmarks, targets
