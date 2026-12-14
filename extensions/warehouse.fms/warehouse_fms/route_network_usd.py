"""Reading and writing the route network as a USD layer (`/World/Fleet/RouteNetwork`)."""
from __future__ import annotations

from pathlib import Path

ROOT = "/World/Fleet/RouteNetwork"


def _num(value: float) -> str:
    return repr(float(value))


def to_usda(network: dict, doc: str = "") -> str:
    """The network as text for a `.usda` layer. Node and edge ids are prim names, so they must be valid identifiers."""
    lines = ["#usda 1.0", "(", f'    doc = "{doc}"', ")", "", 'def Xform "World"', "{", '    def Xform "Fleet"', "    {",
             '        def Scope "RouteNetwork"', "        {", '            def Scope "Nodes"', "            {"]
    for n in network["nodes"]:
        lines += [f'                def Xform "{n["id"]}"', "                {",
                  f'                    custom token warehouse:kind = "{n["kind"]}"',
                  f'                    custom double2 warehouse:xy = ({_num(n["x"])}, {_num(n["y"])})']
        if n.get("port"):
            lines.append(f'                    custom string warehouse:port = "{n["port"]}"')
        lines.append("                }")
    lines += ["            }", '            def Scope "Edges"', "            {"]
    for e in network["edges"]:
        points = ", ".join(f"({_num(x)}, {_num(y)})" for x, y in e["points"])
        roles = ", ".join(f'"{r}"' for r in e["roles"])
        lines += [f'                def Xform "{e["id"]}"', "                {",
                  f'                    custom string warehouse:a = "{e["a"]}"', f'                    custom string warehouse:b = "{e["b"]}"',
                  f"                    custom double2[] warehouse:points = [{points}]",
                  f'                    custom bool warehouse:oneWay = {"true" if e.get("one_way") else "false"}',
                  f"                    custom token[] warehouse:roles = [{roles}]"]
        if e.get("resource"):
            lines.append(f'                    custom string warehouse:resource = "{e["resource"]}"')
        lines.append("                }")
    lines += ["            }", '            def Scope "Resources"', "            {"]
    for r in network["resources"]:
        b = ", ".join(_num(v) for v in r["bounds"])
        lines += [f'                def Scope "{r["name"]}"', "                {",
                  f'                    custom token warehouse:kind = "{r["kind"]}"',
                  f"                    custom double4 warehouse:bounds = ({b})", "                }"]
    lines += ["            }", "        }", "    }", "}", ""]
    return "\n".join(lines)


def write_usda(network: dict, path, doc: str = "") -> None:
    Path(path).write_text(to_usda(network, doc), encoding="utf-8", newline="\n")


def read_usda(path_or_stage) -> dict:
    """The network authored in a layer or stage, in the canonical dictionary form."""
    from pxr import Usd

    stage = path_or_stage if isinstance(path_or_stage, Usd.Stage) else Usd.Stage.Open(str(path_or_stage), Usd.Stage.LoadNone)
    root = stage.GetPrimAtPath(ROOT)
    if not root:
        raise ValueError(f"No route network at {ROOT}")

    def value(prim, name):
        attr = prim.GetAttribute("warehouse:" + name)
        return attr.Get() if attr else None

    nodes = [{"id": p.GetName(), "kind": str(value(p, "kind")), "x": float(value(p, "xy")[0]), "y": float(value(p, "xy")[1]),
              "port": value(p, "port")} for p in root.GetChild("Nodes").GetChildren()]
    edges = [{"id": p.GetName(), "a": value(p, "a"), "b": value(p, "b"), "points": [[float(x), float(y)] for x, y in value(p, "points")],
              "one_way": bool(value(p, "oneWay")), "roles": sorted(str(r) for r in value(p, "roles") or []),
              "resource": value(p, "resource")} for p in root.GetChild("Edges").GetChildren()]
    resources = [{"name": p.GetName(), "kind": str(value(p, "kind")), "bounds": [float(v) for v in value(p, "bounds")]}
                 for p in root.GetChild("Resources").GetChildren()]
    return {"nodes": sorted(nodes, key=lambda n: n["id"]), "edges": sorted(edges, key=lambda e: e["id"]),
            "resources": sorted(resources, key=lambda r: r["name"])}
