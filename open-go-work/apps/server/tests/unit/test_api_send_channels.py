"""/api/send 与 /api/send-file 按接收者会话渠道路由:IM 会话不能再被误投给微信 bridge。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routes import router as api_router
from config import Settings

H = {"x-admin-key": "k"}


class Ledger:
    def __init__(self) -> None:
        self.deliveries: list[tuple[str, str]] = []
        self.finished: list[tuple[int, str]] = []

    def record_outbound(self, **_: Any) -> int:
        return 7

    def add_delivery(self, _id: int, *, channel: str, status: str, **_: Any) -> None:
        self.deliveries.append((channel, status))

    def finish_outbound(self, out_id: int, *, status: str, **_: Any) -> None:
        self.finished.append((out_id, status))


class Bridge:
    def __init__(self) -> None:
        self.bot: object | None = object()
        self.texts: list[tuple[str, str]] = []

    def send_text(self, to: str, text: str) -> None:
        self.texts.append((to, text))


class Router:
    def __init__(self, fail: bool = False) -> None:
        self.texts: list[tuple[str, str]] = []
        self.files: list[tuple[str, Path]] = []
        self.fail = fail

    def send_text(self, to: str, text: str) -> None:
        if self.fail:
            raise RuntimeError("钉钉未连接")
        self.texts.append((to, text))

    def send_file(self, to: str, path: Path) -> None:
        self.files.append((to, path))


class Projects:
    def __init__(self, cwd: Path) -> None:
        self._p = type("P", (), {"cwd": str(cwd), "node_id": None})()

    def list_all(self) -> list[Any]:
        return [self._p]


def rig(tmp_path: Path, sender_router: Router | None = None, bot: bool = True):
    app = FastAPI()
    app.include_router(api_router)
    st = app.state
    st.settings = Settings(_env_file=None, admin_key="k")
    st.ledger, st.bridge = Ledger(), Bridge()
    st.bridge.bot = object() if bot else None
    st.sender_router = sender_router
    st.projects = Projects(tmp_path)
    return TestClient(app), st


def test_should_send_wechat_text_through_the_bridge_as_before(tmp_path: Path) -> None:
    client, st = rig(tmp_path, Router())
    assert client.post("/api/send", params={"to": "wxid_a", "text": "hi"}, headers=H).json() == {
        "ok": True
    }
    assert st.bridge.texts == [("wxid_a", "hi")] and st.ledger.deliveries == [("ilink", "sent")]


def test_should_route_dingtalk_text_to_the_router_and_record_its_channel(tmp_path: Path) -> None:
    router = Router()
    client, st = rig(tmp_path, router, bot=False)  # 微信 bot 没起也不影响钉钉
    r = client.post("/api/send", params={"to": "dingtalk:g:c1", "text": "hi"}, headers=H)
    assert r.json() == {"ok": True}
    assert router.texts == [("dingtalk:g:c1", "hi")] and st.bridge.texts == []
    assert st.ledger.deliveries == [("dingtalk", "sent")]


def test_should_report_failure_when_the_im_channel_is_not_connected(tmp_path: Path) -> None:
    client, st = rig(tmp_path, Router(fail=True))
    r = client.post("/api/send", params={"to": "feishu:oc_1", "text": "hi"}, headers=H)
    assert r.status_code == 502 and "未连接" in r.json()["msg"]
    assert st.ledger.deliveries == [("feishu", "failed")]


def test_should_send_files_to_im_channels_via_the_router(tmp_path: Path) -> None:
    deliver = tmp_path / "deliver"
    deliver.mkdir()
    f = deliver / "a.txt"
    f.write_text("x")
    router = Router()
    client, st = rig(tmp_path, router, bot=False)
    r = client.post("/api/send-file", params={"to": "dingtalk:u:s1", "path": str(f)}, headers=H)
    assert r.json() == {"ok": True, "file": "a.txt"}
    assert router.files == [("dingtalk:u:s1", f.resolve())]
    assert st.ledger.deliveries == [("dingtalk", "sent")]
