"""全局推送指纹要感知机器上下线:否则聊天页的「机器不可用」锁定要等 60s 对账轮询才解除。"""
from types import SimpleNamespace
from typing import Any

from api.routes import _hub_fingerprint
from modules.open_workd.application.connection_registry import ConnectionRegistry


class _Bridge:
    def status(self) -> dict[str, Any]:
        return {"state": "ok", "stats": {}}


class _Approvals:
    def list(self, _sender: object) -> list[dict[str, Any]]:
        return []


def _state(registry: ConnectionRegistry) -> Any:
    return SimpleNamespace(
        bridge=_Bridge(), approvals=_Approvals(), im_lanes=None,
        open_workd=SimpleNamespace(registry=registry),
    )


def test_should_change_fingerprint_when_node_goes_online_or_offline() -> None:
    registry = ConnectionRegistry()
    state = _state(registry)
    before = _hub_fingerprint(state)
    registry._links[7] = object()  # type: ignore[assignment]  # 只关心「有无连接」
    online = _hub_fingerprint(state)
    del registry._links[7]
    assert online != before
    assert _hub_fingerprint(state) == before


def test_should_change_fingerprint_when_a_session_starts_or_stops_running() -> None:
    """侧栏「运行中」点要即时翻:指纹含在途会话集合,否则得等 60s 对账。"""
    running: list[str] = []
    state = _state(ConnectionRegistry())
    state.claude = SimpleNamespace(busy_session_ids=lambda: list(running))
    before = _hub_fingerprint(state)
    running.append("cc-1")
    assert _hub_fingerprint(state) != before
    running.clear()
    assert _hub_fingerprint(state) == before
