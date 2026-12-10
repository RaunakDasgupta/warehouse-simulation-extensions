"""Mission acceptance and vehicle handoff policy."""

from typing import Any

from .route_preflight import preflight_route


STARTABLE_MISSION_STATUSES = frozenset({"queued", "mission_claimed"})
FAILED_MISSION_STATUSES = frozenset({"nav2_failed", "mission_failed", "timed_out"})


class FmsDispatch:
    preflight_route = staticmethod(preflight_route)

    @staticmethod
    def mission_id(mission: dict[str, Any] | None) -> str | None:
        if not mission:
            return None
        value = mission.get("missionId", mission.get("id"))
        return str(value) if value is not None else None

    @staticmethod
    def can_start(mission: Any) -> bool:
        return (
            isinstance(mission, dict)
            and bool(mission.get("missionId"))
            and str(mission.get("status", "")) in STARTABLE_MISSION_STATUSES
        )

    @staticmethod
    def poll_path(startup_poll: bool) -> str:
        return "/simulation/status" if startup_poll else "/simulation/missions/next"

    @staticmethod
    def handoff_status(state: dict[str, Any]) -> str:
        status = str(state.get("status", "waiting_for_nav2"))
        if status in FAILED_MISSION_STATUSES:
            return "failed"
        if status == "nav2_arrived":
            return "arrived"
        return "pending"
