"""Creating a load at its source: space and stock reserved first, the scene change journalled and verified, then confirmed."""
from __future__ import annotations

from dataclasses import dataclass

try:
    from . import load_spawn
except ImportError:  # loaded by path outside the package; the caller registers `load_spawn` first
    import load_spawn


@dataclass(frozen=True)
class Outcome:
    status: str  # created, already_present or waiting
    path: str | None = None
    detail: str = ""


def reserve_and_journal(api, port: str, load_id: str, epoch: int | None, mission_id: int = 0) -> Outcome | None:
    """Network phase 1: reserve the source slot (the API also checks the stock) and journal the scene change.

    Returns an `Outcome("waiting")` when the source is not free, otherwise None.
    """
    try:
        api.slot_reserve(port, load_id, epoch=epoch)
    except RuntimeError as error:
        if type(error).__name__ != "ConflictError":  # only a refusal means "wait"; real failures must surface
            raise
        return Outcome("waiting", detail=str(error))
    if epoch is not None:
        api.record_effect(f"spawn:{load_id}", mission_id, "spawn_load", epoch)
    return None


def create_in_scene(stage, port: str, load_id: str, contents: list[dict]) -> Outcome:
    """Scene phase (Kit thread): check the scene first, then create the one object."""
    already = load_id in load_spawn.scene_loads(stage)
    return Outcome("already_present" if already else "created", load_spawn.spawn_load(stage, port, load_id, contents))


def confirm(api, port: str, load_id: str, epoch: int | None, created: bool) -> None:
    """Network phase 2: verify the journalled effect and, if the object exists, tell the ledger."""
    if epoch is not None:
        api.verify_effect(f"spawn:{load_id}", created)
    if created:
        api.slot_spawn(port, load_id, epoch=epoch)


def create_load_at_source(api, stage, port: str, load_id: str, contents: list[dict], *, epoch: int | None = None,
                          mission_id: int = 0) -> Outcome:
    waiting = reserve_and_journal(api, port, load_id, epoch, mission_id)
    if waiting is not None:
        return waiting
    try:
        outcome = create_in_scene(stage, port, load_id, contents)
    except Exception:
        confirm(api, port, load_id, epoch, False)
        raise
    confirm(api, port, load_id, epoch, True)
    return outcome
