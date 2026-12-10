"""Fingerprint inputs to the Phase 1 launch. Capturing a revision is not acceptance."""

import argparse
import hashlib
import importlib.metadata
import json
from pathlib import Path
import platform
import subprocess
from urllib.request import urlopen
import xml.etree.ElementTree as ET


ROOT = Path(__file__).resolve().parents[3]
MAP = "warehouse.vehicles/maps/map-20261202-112654-808738"
PACKAGES = {"simulator": "warehouse_simulator", "fms": "warehouse_fms", "vehicles": "forklift_nav2",
            "stations": "warehouse_stations", "wms": "warehouse_wms"}
CARTER = ("https://omniverse-content-production.s3-us-west-2.amazonaws.com/Assets/Isaac/6.0/"
          "Isaac/Samples/ROS2/Robots/Nova_Carter_ROS.usd")


def source_files(directory, suffixes):
    if not directory.is_dir():
        raise FileNotFoundError(directory)
    for path in sorted(directory.rglob("*")):
        if path.is_file() and path.suffix in suffixes and not any(
                item.startswith(".") or item == "__pycache__" for item in path.relative_to(directory).parts):
            yield path


def inventory(store, ros, isaac):
    files = {}

    def add(root, label, paths):
        for path in paths:
            with path.open("rb") as stream:
                files[f"{label}/{path.relative_to(root).as_posix()}"] = hashlib.file_digest(stream, "sha256").hexdigest()

    for name, pkg in PACKAGES.items():
        folder = ROOT / ("warehouse." + name)
        for sub, suffixes in [(pkg, {".py"}), ("tests", {".py"}),
                              ("config", {".toml", ".yaml", ".xml", ".py", ".json", ".usda"})]:
            add(ROOT, "exts", source_files(folder / sub, suffixes))
    add(ROOT, "exts", source_files(ROOT / "warehouse.simulator/tools/gate0", {".py", ".ps1", ".xml"}))
    add(ROOT, "exts", source_files(ROOT / "warehouse.vehicles/scenes", {".usd", ".usda"}))
    add(ROOT, "exts", [ROOT / f for f in ("warehouse.simulator/Final_Assembly.usd",
        "warehouse.fms/warehouse_fms_ros.py", "warehouse.vehicles/requirements.txt",
        MAP + "/map.yaml", MAP + "/map.png", MAP + "/scene.json")])
    for sub in ("backend/app", "backend/tests", "frontend/src", "frontend/public"):
        add(store, "storefront", source_files(store / sub, {".py", ".ts", ".tsx", ".css", ".svg", ".png", ".jpg"}))
    add(store, "storefront", [store / f for f in ("backend/pyproject.toml", "backend/requirements.txt",
        "backend/requirements-dev.txt", "frontend/package-lock.json", "frontend/package.json",
        "frontend/tsconfig.json", "frontend/vite.config.ts", "frontend/index.html",
        "frontend/node_modules/.package-lock.json")])
    add(ros, "ros", [ros / f for f in ("pixi.lock", "pixi.toml")])
    add(isaac, "isaac", [isaac / "VERSION", isaac / "apps/isaacsim.exp.base.python.kit"])
    return files


def output(*args):
    return subprocess.check_output(args, text=True, timeout=30).strip()


def fingerprint(store, ros, isaac):
    prefix = ros / ".pixi/envs/default"
    versions = {"isaac_build": (isaac / "VERSION").read_text().strip(),
                "verification_python": platform.python_version(), "pixi": output("pixi", "--version"),
                "backend_python": output(store / "backend/venv/Scripts/python.exe", "--version"),
                "ros_python": output(prefix / "python.exe", "--version"), "node": output("node", "--version"),
                "windows": platform.version(),
                "gpu": output("nvidia-smi", "--query-gpu=name,driver_version,memory.total", "--format=csv,noheader")}
    for pkg in ("usd-core", "pillow", "pyyaml", "pytest"):
        versions[pkg] = importlib.metadata.version(pkg)
    backend_packages = output(store / "backend/venv/Scripts/python.exe", "-c",
        "import importlib.metadata as m;print('\\n'.join(sorted(d.metadata['Name']+'=='+d.version for d in m.distributions())))")
    versions["installed_backend_distributions_sha256"] = hashlib.sha256(backend_packages.encode()).hexdigest()
    # This remote entry has nested payloads: this is a top-layer identity, not an offline asset mirror.
    with urlopen(CARTER, timeout=15) as response:
        versions["vendor_carter_entry_sha256"] = hashlib.file_digest(response, "sha256").hexdigest()
    for pkg in ("nav2_bringup", "nav2_controller", "nav2_smac_planner", "rclpy", "ros_environment"):
        versions[pkg] = ET.parse(prefix / "Library/share" / pkg / "package.xml").getroot().findtext("version")
        if not versions[pkg]:
            raise ValueError(f"No installed version for {pkg}")
    return {"versions": versions, "files": inventory(store, ros, isaac)}


def drift(expected, actual):
    differences = []
    for group in sorted(expected.keys() | actual.keys()):
        left, right = expected.get(group, {}), actual.get(group, {})
        for key in sorted(left.keys() | right.keys()):
            if key not in left or key not in right or left[key] != right[key]:
                change = "removed" if key not in right else "added" if key not in left else "changed"
                differences.append(f"{group}.{key}: {change}")
    return differences


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--capture", type=Path, help="Create a new baseline; never overwrites")
    mode.add_argument("--verify", type=Path, help="Compare installed inputs with a saved baseline")
    parser.add_argument("--storefront", type=Path, default=Path(r"C:\storefront"))
    parser.add_argument("--ros", type=Path, default=Path(r"C:\IsaacSim-ros_workspaces\jazzy_ws"))
    parser.add_argument("--isaac", type=Path, default=Path(r"C:\isaacsim"))
    args = parser.parse_args()
    actual = fingerprint(args.storefront, args.ros, args.isaac)
    if args.capture:
        with args.capture.open("x", encoding="utf-8") as stream:
            json.dump(actual, stream, sort_keys=True, indent=2)
            stream.write("\n")
        print(f"Captured {len(actual['files'])} input hashes (not a Gate 0 pass)")
        return 0
    differences = drift(json.loads(args.verify.read_text(encoding="utf-8")), actual)
    if differences:
        print("\n".join(differences))
        return 1
    print(f"Matched {len(actual['files'])} input hashes and {len(actual['versions'])} version identifiers")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
