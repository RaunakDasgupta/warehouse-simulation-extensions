"""Keeps the fleet lidar out of the PhysX step. Pressing Start plays the timeline, and with the planar lidar (`FleetScan`, an
IsaacRaycastSensor) active this Isaac 6.0.1 build crashes natively inside isaacsim.sensors.experimental.physics (seen in the Kit
crash report of a full interactive session; Gate 0 hit the same crash headless). Until that is understood the sensor and the
telemetry nodes that read it are switched off in the session layer; the scene file is never edited. pxr only, so pytest runs it."""
from __future__ import annotations

from pxr import Sdf, Usd

SENSOR_NAME = "FleetScan"
GRAPH_NAME = "Telemetry"
# Nodes that read or publish the lidar and its mount frame. Odometry and the chassis TF keep running; the map -> odom frame Nav2 plans in is
# published by each Nav2 stack (see suspend_map_tf).
LIDAR_NODES = ("RayRead", "Scan", "MountTF", "MountPose")


def suspend_lidar(stage: Usd.Stage, vehicles_root: str = "/World/Fleet/Vehicles") -> list[str]:
    """Deactivate every FleetScan sensor and the telemetry nodes that read it. Returns the paths switched off (empty if none)."""
    root = stage.GetPrimAtPath(vehicles_root)
    if not root:
        return []
    off: list[str] = []
    for record in root.GetChildren():
        sensors = [p for p in Usd.PrimRange(record) if p.GetName() == SENSOR_NAME]
        for graph in (p for p in Usd.PrimRange(record) if p.GetName() == GRAPH_NAME and p.GetTypeName() == "OmniGraph"):
            parent = graph.GetParent()
            mount = graph.GetChild("MountPose")
            relation = mount.GetRelationship("inputs:targetPrims") if mount else None
            if relation and parent:
                # A node keeps evaluating even when switched off, so it must not point at the prim that is going away. Retarget it
                # while it is still live: OmniGraph stops following a switched-off node's prim, and a later change never reached it
                # (both AGVs warned "FleetScan/Rays not found on stage", 2026-12-16).
                relation.SetTargets([parent.GetPath()])
            for name in LIDAR_NODES:
                node = graph.GetChild(name)
                if node:
                    node.SetActive(False)
                    off.append(str(node.GetPath()))
        for sensor in sensors:
            sensor.SetActive(False)
            off.append(str(sensor.GetPath()))
    return off


def suspend_map_tf(stage: Usd.Stage, vehicles_root: str = "/World/Fleet/Vehicles") -> list[str]:
    """Switch off the telemetry `MapTF` publishers. Each Nav2 stack publishes the (identity) map -> odom transform as a static one instead: the
    dynamic copy stops refreshing a few seconds into a run, and tf2 will not extrapolate it, so the controller then aborts on 'transform data too
    old' and the forklift's command gate times out. Returns the paths switched off."""
    root = stage.GetPrimAtPath(vehicles_root)
    off: list[str] = []
    for record in root.GetChildren() if root else ():
        for graph in (p for p in Usd.PrimRange(record) if p.GetName() == GRAPH_NAME and p.GetTypeName() == "OmniGraph"):
            node = graph.GetChild("MapTF")
            if node and node.IsActive():
                node.SetActive(False)
                off.append(str(node.GetPath()))
    return off


def describe(off: list[str]) -> str:
    sensors = sum(1 for path in off if path.rsplit("/", 1)[-1] == SENSOR_NAME)
    return (f"Lidar off ({sensors} sensors): the physics sensor crashes this Isaac build when the timeline plays. "
            "Set /exts/warehouse.simulator/enableLidar to true to try it") if off else ""
