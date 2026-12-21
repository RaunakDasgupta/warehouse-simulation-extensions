"""The parameter baseline (V8 slide 27, arch slides 109-110): one record per tunable value, with its unit, range and source."""
import json
from dataclasses import dataclass
from pathlib import Path

BASES = ("agreed", "derived", "assumption", "manufacturer", "to_validate")  # slide 27 "Basis"


@dataclass(frozen=True)
class Parameter:
    name: str
    unit: str
    baseline: float
    range: tuple | None  # (low, high) or None while not set
    basis: str
    confidence: str | None
    owner: str | None
    validation_status: str
    phase: str
    slide: str
    note: str = ""


@dataclass(frozen=True)
class Baseline:
    revision: str
    parameters: dict

    def values(self):
        return {name: p.baseline for name, p in self.parameters.items()}


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def parse_baseline(data):
    parameters = {}
    for r in data["parameters"]:
        p = Parameter(r["name"], r["unit"], r["baseline"], tuple(r["range"]) if r.get("range") else None, r["basis"], r.get("confidence"),
                      r.get("owner"), r["validationStatus"], r["phase"], r["slide"], r.get("note", ""))
        if p.name in parameters:
            raise ValueError(f"parameter baseline: {p.name} is listed twice")
        if not p.unit or p.basis not in BASES:
            raise ValueError(f"parameter baseline: {p.name} needs a unit and a basis from {BASES}")
        if p.range and not p.range[0] <= p.baseline <= p.range[1]:
            raise ValueError(f"parameter baseline: {p.name} = {p.baseline} lies outside its range {p.range}")
        parameters[p.name] = p
    return Baseline(data["revision"], parameters)


def load_baseline(path):
    return parse_baseline(read_json(path))


def open_fields(baseline):
    """The slide 27 fields not assigned yet, e.g. 'charging.request_soc: no range'. They are reported, never filled in by guess."""
    return [f"{p.name}: no {label}" for p in baseline.parameters.values()
            for label, value in (("range", p.range), ("confidence", p.confidence), ("owner", p.owner)) if value is None]
