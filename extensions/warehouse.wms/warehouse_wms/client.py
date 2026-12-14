"""HTTP client for the existing warehouse storefront API."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote


class ConflictError(RuntimeError):
    """The API refused because the request conflicts with the current state (HTTP 409), for example an occupied slot."""


def _message(error: urllib.error.HTTPError) -> str:
    try:
        return str(json.loads(error.read().decode("utf-8")).get("message") or "HTTP 409")
    except (ValueError, OSError, AttributeError):
        return "HTTP 409"


REQUEST_SECONDS = 5.0  # every call runs on a worker thread, never the Kit thread; a loaded PC can take longer than a second per request


def _request_json(method: str, url: str, body: dict[str, Any] | None = None, *,
                  token_env: str = "WAREHOUSE_MISSION_TOKEN") -> Any | None:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    request = urllib.request.Request(url, data=data, method=method)
    request.add_header("Accept", "application/json")
    token = os.environ.get(token_env)
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    if data is not None:
        request.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=REQUEST_SECONDS) as response:
            if response.status == 204:
                return None
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        if error.code == 409:
            raise ConflictError(f"WMS {method} {request.selector}: {_message(error)}") from error
        raise RuntimeError(f"WMS {method} {request.selector}: HTTP {error.code}") from error
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as error:
        raise RuntimeError(f"WMS {method} {request.selector} failed: {error}") from error


class WmsClient:
    def __init__(self, base_url: Callable[[], str]):
        self._base_url = base_url

    def request(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any | None:
        base_url = self._base_url().rstrip("/")
        if not base_url:
            return None
        return _request_json(method, f"{base_url}{path}", body)

    def status(self) -> Any | None:
        return self.request("GET", "/simulation/status")

    def storefront_rows(self, resource: str) -> list[dict[str, Any]]:
        if resource not in ("orders", "products"):
            raise ValueError("Expected orders or products")
        base_url = self._base_url().rstrip("/")
        if not base_url:
            raise ValueError("Storefront API URL is not configured")
        rows = _request_json("GET", f"{base_url}/{resource}", token_env="WAREHOUSE_STOREFRONT_TOKEN")
        if not isinstance(rows, list) or not all(isinstance(row, dict) and row.get("id") for row in rows):
            raise ValueError(f"Invalid {resource} list from storefront")
        return rows

    def next_mission(self) -> Any | None:
        return self.request("GET", "/simulation/missions/next")

    def seed_demo(self, retail: int = 2, bulk: int = 1, replenishments: int = 2) -> Any | None:
        """Ask the storefront to place demo orders and replenishment requests, so a run has work to show."""
        return self.request("POST", "/simulation/demo/seed", {"retail": retail, "bulk": bulk, "replenishments": replenishments})

    def claim_order(self, order_id: str) -> Any | None:
        """Claim the pending mission of one order (None when it is not pending or the run is not running)."""
        return self.request("GET", f"/simulation/missions/next?order={quote(str(order_id), safe='')}")

    def load_receipt(self, code: str, location: str, run_id: str | None = None, epoch: int | None = None) -> Any | None:
        body = {"location": location, **({"runId": run_id} if run_id else {}), **({"epoch": epoch} if epoch is not None else {})}
        return self.request("POST", f"/simulation/loads/{quote(code, safe='')}/receipt", body)

    def route_history(self) -> Any | None:
        return self.request("GET", "/simulation/routes/revisions")

    def active_route(self) -> Any | None:
        return self.request("GET", "/simulation/routes/active")

    def save_route(self, network: dict, network_hash: str, note: str | None = None) -> Any | None:
        body = {"network": network, "networkHash": network_hash}
        if note:
            body["note"] = note
        return self.request("POST", "/simulation/routes/revisions", body)

    def validate_route(self, number: int, network_hash: str, passed: bool, issues: list[dict[str, str]]) -> Any | None:
        return self.request("POST", f"/simulation/routes/revisions/{int(number)}/validation",
                            {"networkHash": network_hash, "passed": passed, "issues": issues})

    def activate_route(self, number: int, held_resources: list[str], active_jobs: int) -> Any | None:
        return self.request("POST", f"/simulation/routes/revisions/{int(number)}/activate",
                            {"clearance": {"heldResources": held_resources, "activeJobs": active_jobs}})

    def slots(self) -> Any | None:
        return self.request("GET", "/simulation/slots")

    def sync_slots(self, ports: list[dict[str, Any]]) -> Any | None:
        return self.request("POST", "/simulation/slots/sync", {"ports": ports})

    def _slot(self, port: str, action: str, **body: Any) -> Any | None:
        payload = {key: value for key, value in body.items() if value is not None}
        return self.request("POST", f"/simulation/slots/{quote(port, safe='')}/{action}", payload)

    def slot_reserve(self, port: str, load_id: str, vehicle: str | None = None, epoch: int | None = None) -> Any | None:
        return self._slot(port, "reserve", loadId=load_id, vehicle=vehicle, epoch=epoch)

    def slot_spawn(self, port: str, load_id: str, epoch: int | None = None) -> Any | None:
        return self._slot(port, "spawn", loadId=load_id, epoch=epoch)

    def slot_departure(self, port: str, load_id: str, vehicle: str, epoch: int | None = None) -> Any | None:
        return self._slot(port, "departure", loadId=load_id, vehicle=vehicle, epoch=epoch)

    def slot_placement(self, port: str, load_id: str, vehicle: str, epoch: int | None = None) -> Any | None:
        return self._slot(port, "placement", loadId=load_id, vehicle=vehicle, epoch=epoch)

    def record_effect(self, key: str, mission_id: int, kind: str, epoch: int) -> Any | None:
        return self.request("POST", "/simulation/runs/current/effects",
                            {"key": key, "missionId": mission_id, "kind": kind, "epoch": epoch})

    def verify_effect(self, key: str, observed: bool) -> Any | None:
        return self.request("POST", f"/simulation/runs/current/effects/{quote(key, safe='')}/verify", {"observed": observed})

    def stock(self) -> Any | None:
        return self.request("GET", "/simulation/stock")

    def loads(self) -> Any | None:
        return self.request("GET", "/simulation/loads")

    def discard_load(self, load_id: str, epoch: int | None = None) -> Any | None:
        """The warehouse removed the object of a load whose order is being cancelled."""
        return self.request("POST", f"/simulation/loads/{quote(load_id, safe='')}/discard",
                            {} if epoch is None else {"epoch": epoch})

    def transports(self) -> Any | None:
        return self.request("GET", "/simulation/transports")

    def request_replenishment(self, sku: str, qty: int, source: str, system_id: str, location_id: str) -> Any | None:
        return self.request("POST", "/simulation/transports/replenishment",
                            {"sku": sku, "qty": qty, "source": source, "systemId": system_id, "locationId": location_id})

    def request_trolley(self, order_ids: list[str]) -> Any | None:
        return self.request("POST", "/simulation/transports/trolley", {"orderIds": order_ids})

    def accept_transport(self, code: str, location: str) -> Any | None:
        return self.request("POST", f"/simulation/transports/{quote(code, safe='')}/accept", {"location": location})

    def abort_transport(self, code: str) -> Any | None:
        return self.request("POST", f"/simulation/transports/{quote(code, safe='')}/abort")

    def returns(self) -> Any | None:
        return self.request("GET", "/simulation/returns")

    def request_return(self, order_id: str, lines: list[dict[str, Any]]) -> Any | None:
        return self.request("POST", "/simulation/returns", {"orderId": order_id, "lines": lines})

    def decide_return(self, code: str, outcome: str, reason: str | None = None) -> Any | None:
        if outcome not in ("accepted", "rejected", "uncertain"):
            raise ValueError("Expected accepted, rejected or uncertain")
        body = {"outcome": outcome, **({"reason": reason} if reason else {})}
        return self.request("POST", f"/simulation/returns/{quote(code, safe='')}/decision", body)

    def journey(self, code: str) -> Any | None:
        return self.request("GET", f"/simulation/journeys/{quote(code, safe='')}")

    def reconciliation(self) -> Any | None:
        return self.request("GET", "/simulation/reconciliation")

    def validate_inventory_file(self, path: str) -> dict[str, Any]:
        """Send a CSV or Excel inventory sheet to the storefront's check endpoint. Nothing is saved there."""
        base_url = self._base_url().rstrip("/")
        if not base_url:
            raise ValueError("Storefront API URL is not configured")
        file = Path(path)
        content = file.read_bytes()
        if len(content) > 1_000_000:
            raise ValueError("The file is larger than 1 MB")
        boundary = "----warehouse" + uuid.uuid4().hex
        body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{file.name}\"\r\n"
                "Content-Type: application/octet-stream\r\n\r\n").encode() + content + f"\r\n--{boundary}--\r\n".encode()
        request = urllib.request.Request(f"{base_url}/products/import/validate", data=body, method="POST")
        request.add_header("Content-Type", f"multipart/form-data; boundary={boundary}")
        request.add_header("Accept", "application/json")
        token = os.environ.get("WAREHOUSE_STOREFRONT_TOKEN")
        if token:
            request.add_header("Authorization", f"Bearer {token}")
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                result = json.loads(response.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as error:
            raise RuntimeError(f"Inventory check failed: {error}") from error
        if not isinstance(result, dict) or not isinstance(result.get("issues"), list):
            raise ValueError("Invalid inventory check response")
        return result

    def current_run(self) -> Any | None:
        return self.request("GET", "/simulation/runs/current")

    def create_run(self, manifest_sha256: str, scene_sha256: str) -> Any | None:
        return self.request("POST", "/simulation/runs", {"manifestSha256": manifest_sha256, "sceneSha256": scene_sha256})

    def run_action(self, action: str) -> Any | None:
        if action not in ("start", "pause", "stop"):
            raise ValueError("Expected start, pause or stop")
        return self.request("POST", f"/simulation/runs/current/{action}")

    def mission(self, mission_id: str) -> Any | None:
        return self.request("GET", f"/simulation/missions/{quote(str(mission_id), safe='')}")

    def update_mission(self, mission_id: str, payload: dict[str, Any]) -> Any | None:
        path_id = quote(str(mission_id), safe="")
        return self.request("PATCH", f"/simulation/missions/{path_id}", payload)
