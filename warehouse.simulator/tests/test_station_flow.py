import importlib.util
import io
import sys
import urllib.error
from pathlib import Path
from unittest.mock import patch

import pytest
from pxr import Usd

ROOT = Path(__file__).parents[2]


def load(name, relative):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def client_module():
    return load("flow_wms_client", "warehouse.wms/warehouse_wms/client.py")


@pytest.fixture(scope="module")
def flow():
    load("load_spawn", "warehouse.simulator/warehouse_simulator/load_spawn.py")
    return load("station_flow", "warehouse.simulator/warehouse_simulator/station_flow.py")


@pytest.fixture
def stage():
    scene = Usd.Stage.OpenMasked(str(ROOT / "warehouse.simulator" / "Final_Assembly.usd"),
                                 Usd.StagePopulationMask(["/World/Fleet", "/World/Loads"]), Usd.Stage.LoadNone)
    scene.ExpandPopulationMask()
    scene.SetEditTarget(scene.GetSessionLayer())
    return scene


class FakeApi:
    def __init__(self, conflict=None):
        self.calls, self.conflict = [], conflict

    def __getattr__(self, name):
        def call(*args, **kwargs):
            self.calls.append((name, args, kwargs))
            if self.conflict and name == "slot_reserve":
                raise self.conflict
            return {}
        return call


def names(api):
    return [c[0] for c in api.calls]


def test_a_409_is_reported_as_a_conflict_with_the_servers_message(client_module):
    error = urllib.error.HTTPError("http://x/y", 409, "Conflict", {}, io.BytesIO(b'{"message": "AUTOSTORE_OUT is held for CARTON_1."}'))
    with patch("urllib.request.urlopen", side_effect=error):
        with pytest.raises(client_module.ConflictError, match="held for CARTON_1"):
            client_module._request_json("POST", "http://x/y", {})
    other = urllib.error.HTTPError("http://x/y", 500, "Boom", {}, io.BytesIO(b"{}"))
    with patch("urllib.request.urlopen", side_effect=other):
        with pytest.raises(RuntimeError) as caught:
            client_module._request_json("GET", "http://x/y")
    assert not isinstance(caught.value, client_module.ConflictError)


def test_slot_calls_use_the_slot_routes(client_module):
    client = client_module.WmsClient(lambda: "http://api")
    seen = []
    client.request = lambda method, path, body=None: seen.append((method, path, body)) or {}
    client.sync_slots([{"port": "A", "role": "delivery"}])
    client.slot_reserve("AUTOSTORE_OUT", "CARTON_1", vehicle="AMR_CT_01", epoch=2)
    client.slot_spawn("AUTOSTORE_OUT", "CARTON_1", epoch=2)
    client.slot_departure("AUTOSTORE_OUT", "CARTON_1", "AMR_CT_01", epoch=2)
    client.slot_placement("PACKING_IN", "CARTON_1", "AMR_CT_01", epoch=2)
    client.record_effect("spawn:CARTON_1", 7, "spawn_load", 2)
    client.verify_effect("spawn:CARTON_1", True)
    assert seen == [
        ("POST", "/simulation/slots/sync", {"ports": [{"port": "A", "role": "delivery"}]}),
        ("POST", "/simulation/slots/AUTOSTORE_OUT/reserve", {"loadId": "CARTON_1", "vehicle": "AMR_CT_01", "epoch": 2}),
        ("POST", "/simulation/slots/AUTOSTORE_OUT/spawn", {"loadId": "CARTON_1", "epoch": 2}),
        ("POST", "/simulation/slots/AUTOSTORE_OUT/departure", {"loadId": "CARTON_1", "vehicle": "AMR_CT_01", "epoch": 2}),
        ("POST", "/simulation/slots/PACKING_IN/placement", {"loadId": "CARTON_1", "vehicle": "AMR_CT_01", "epoch": 2}),
        ("POST", "/simulation/runs/current/effects", {"key": "spawn:CARTON_1", "missionId": 7, "kind": "spawn_load", "epoch": 2}),
        ("POST", "/simulation/runs/current/effects/spawn%3ACARTON_1/verify", {"observed": True}),
    ]


def test_creating_a_load_reserves_then_journals_then_spawns_then_confirms(flow, stage):
    api = FakeApi()
    result = flow.create_load_at_source(api, stage, "AUTOSTORE_OUT", "CARTON_1001", [{"sku": "R-1"}], epoch=1, mission_id=7)
    assert (result.status, result.path) == ("created", "/World/Loads/CARTON_1001")
    assert names(api) == ["slot_reserve", "record_effect", "verify_effect", "slot_spawn"]
    assert stage.GetPrimAtPath(result.path)


def test_a_repeat_finds_the_object_and_never_spawns_again(flow, stage):
    flow.create_load_at_source(FakeApi(), stage, "AUTOSTORE_OUT", "CARTON_1001", [], epoch=None)
    again = flow.create_load_at_source(FakeApi(), stage, "AUTOSTORE_OUT", "CARTON_1001", [], epoch=None)
    assert again.status == "already_present"
    assert len(stage.GetPrimAtPath("/World/Loads").GetChildren()) == 1


def test_an_occupied_source_makes_the_load_wait_without_touching_the_scene(flow, client_module, stage):
    api = FakeApi(conflict=client_module.ConflictError("AUTOSTORE_OUT is held for CARTON_1."))
    result = flow.create_load_at_source(api, stage, "AUTOSTORE_OUT", "CARTON_2", [], epoch=1)
    assert result.status == "waiting" and "held for CARTON_1" in result.detail
    assert names(api) == ["slot_reserve"] and not stage.GetPrimAtPath("/World/Loads/CARTON_2")


def test_a_failed_spawn_is_journalled_as_absent_and_raised(flow, stage):
    api = FakeApi()
    with pytest.raises(ValueError, match="not an approved source"):
        flow.create_load_at_source(api, stage, "PACKING_IN", "CARTON_3", [], epoch=1)
    assert names(api)[-1] == "verify_effect" and api.calls[-1][1][1] is False
    assert "slot_spawn" not in names(api)
