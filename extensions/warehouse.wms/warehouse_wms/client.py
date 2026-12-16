"""HTTP client for the shop (storefront backend): its order and product lists, the inventory-sheet check, and raw requests for the
thin order API (order_sync.StorefrontOrders). The warehouse itself is the extensions' own ledger (ledger.py), not this client."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Callable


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
