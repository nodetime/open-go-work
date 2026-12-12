"""飞书门面服务 + HTTP 接口:真实仓储 + 假的注册器/网关。"""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from config import Settings
from infrastructure.db import make_engine
from modules.feishu import FeishuService, feishu_router
from modules.feishu.domain.binding import FeishuBinding
from modules.feishu.domain.registration import RegistrationResult
from modules.feishu.infrastructure.qr import qr_data_uri
from modules.feishu.infrastructure.store import SqliteFeishuStore

ADMIN = {"x-admin-key": "k"}


class FakeRunner:
    def __init__(self) -> None:
        self.release = threading.Event()
        self.qr = threading.Event()
        self.modes: list[bool] = []
        self.app_ids: list[str | None] = []

    def run(
        self,
        on_qr: Any,
        cancel: threading.Event,
        create_only: bool = True,
        app_id: str | None = None,
    ) -> RegistrationResult:
        self.modes.append(create_only)
        self.app_ids.append(app_id)
        on_qr("https://accounts.feishu.cn/qr?abc", 600)
        self.qr.set()
        while not (self.release.is_set() or cancel.is_set()):
            time.sleep(0.01)
        if cancel.is_set():
            from modules.feishu.domain.errors import RegistrationFailed

            raise RegistrationFailed("cancelled")
        return RegistrationResult("cli_new", "the-secret", "ou_owner", "feishu")


class FakeTransport:
    def bot_open_id(self) -> str:
        return "ou_bot"


class FakeGateway:
    def __init__(self) -> None:
        self.started: list[str] = []
        self.stopped = 0
        self.state = "stopped"
        self.last_error = ""

    def start(self, binding: FeishuBinding) -> FakeTransport:
        self.started.append(binding.app_id)
        self.state = "connected"
        return FakeTransport()

    def stop(self) -> None:
        self.stopped += 1
        self.state = "stopped"

    def transport(self) -> FakeTransport | None:
        return FakeTransport() if self.state == "connected" else None


class Rig:
    def __init__(
        self,
        client: TestClient,
        svc: FeishuService,
        runner: FakeRunner,
        gw: FakeGateway,
        store: SqliteFeishuStore,
    ) -> None:
        self.client, self.svc, self.runner, self.gw, self.store = client, svc, runner, gw, store

    def get(self, path: str) -> Any:
        return self.client.get(path, headers=ADMIN)


@pytest.fixture()
def rig(tmp_path: Path) -> Iterator[Rig]:
    store = SqliteFeishuStore(make_engine(f"sqlite:///{tmp_path}/f.db"))
    runner, gw = FakeRunner(), FakeGateway()
    app = FastAPI()
    app.include_router(feishu_router)
    app.state.settings = Settings(_env_file=None, admin_key="k")
    with TestClient(app) as client:
        loop = asyncio.new_event_loop()
        t = threading.Thread(target=loop.run_forever, daemon=True)
        t.start()
        svc = FeishuService(
            store=store,
            runner=runner,
            gateway=gw,
            loop=loop,  # type: ignore[arg-type]
            credential_checker=lambda app_id, secret, brand: "ou_bot",
        )
        app.state.feishu = svc
        yield Rig(client, svc, runner, gw, store)
        loop.call_soon_threadsafe(loop.stop)


def wait_for(cond: Any, timeout: float = 3.0) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return
        time.sleep(0.02)
    raise AssertionError("condition not met")


def test_should_require_admin_key(rig: Rig) -> None:
    assert rig.client.get("/api/feishu").status_code == 401
    assert rig.client.post("/api/feishu/register/start").status_code == 401


def test_should_report_unbound_initially(rig: Rig) -> None:
    body = rig.get("/api/feishu").json()
    assert body["bound"] is False


def test_should_scan_to_bind_end_to_end_and_never_leak_secret(rig: Rig) -> None:
    started = rig.client.post("/api/feishu/register/start", headers=ADMIN).json()
    assert started["state"] == "waiting"
    rig.runner.qr.wait(2)
    polled = rig.get("/api/feishu/register/status").json()
    assert polled["qr_url"] == "https://accounts.feishu.cn/qr?abc"
    assert polled["qr_image"].startswith("data:image/svg+xml;base64,")
    rig.runner.release.set()
    wait_for(lambda: rig.get("/api/feishu/register/status").json()["state"] == "bound")
    wait_for(lambda: rig.gw.started == ["cli_new"])  # 绑定后自动拉起连接
    status = rig.get("/api/feishu")
    body = status.json()
    assert (
        body["bound"] is True
        and body["app_id"] == "cli_new"
        and body["owner_open_id"] == "ou_owner"
    )
    assert body["group_scope"] == "everyone" and body["allowlist"] == []
    assert "the-secret" not in status.text and "app_secret" not in body
    wait_for(lambda: (rig.store.get() or object()).bot_open_id == "ou_bot")  # type: ignore[attr-defined]


def test_should_cancel_registration_back_to_idle(rig: Rig) -> None:
    rig.client.post("/api/feishu/register/start", headers=ADMIN)
    rig.runner.qr.wait(2)
    assert rig.client.post("/api/feishu/register/cancel", headers=ADMIN).json()["state"] == "idle"
    assert rig.store.get() is None


def test_should_update_policy_and_validate_open_ids(rig: Rig) -> None:
    rig.store.save(
        app_id="cli_1",
        app_secret="s",
        brand="feishu",
        owner_open_id="ou_o",
        tenant_id=None,
        owner_user_id=None,
    )
    ok = rig.client.patch(
        "/api/feishu/policy",
        headers=ADMIN,
        json={"group_scope": "allowlist", "allowlist": ["ou_a", "ou_b", "ou_a"]},
    )
    assert ok.status_code == 200
    assert (ok.json()["group_scope"], ok.json()["allowlist"]) == ("allowlist", ["ou_a", "ou_b"])
    bad = rig.client.patch(
        "/api/feishu/policy",
        headers=ADMIN,
        json={"group_scope": "allowlist", "allowlist": ["not-an-open-id"]},
    )
    assert bad.status_code == 422
    wrong_scope = rig.client.patch(
        "/api/feishu/policy", headers=ADMIN, json={"group_scope": "nobody", "allowlist": []}
    )
    assert wrong_scope.status_code == 422


def test_should_404_policy_update_when_unbound(rig: Rig) -> None:
    r = rig.client.patch(
        "/api/feishu/policy", headers=ADMIN, json={"group_scope": "everyone", "allowlist": []}
    )
    assert r.status_code == 404


def test_should_unbind_stop_gateway_and_clear_credentials(rig: Rig) -> None:
    rig.store.save(
        app_id="cli_1",
        app_secret="s",
        brand="feishu",
        owner_open_id="ou_o",
        tenant_id=None,
        owner_user_id=None,
    )
    assert rig.client.delete("/api/feishu", headers=ADMIN).json() == {"ok": True}
    assert rig.store.get() is None and rig.gw.stopped >= 1
    assert rig.get("/api/feishu").json()["bound"] is False


def test_should_connect_existing_binding_on_startup(rig: Rig) -> None:
    rig.store.save(
        app_id="cli_old",
        app_secret="s",
        brand="feishu",
        owner_open_id="ou_o",
        tenant_id=None,
        owner_user_id=None,
    )
    asyncio.run_coroutine_threadsafe(rig.svc.start_if_bound(), rig.svc._loop).result(3)
    assert rig.gw.started == ["cli_old"]
    assert rig.store.get().bot_open_id == "ou_bot"  # type: ignore[union-attr]


def test_should_render_qr_svg_data_uri() -> None:
    import base64

    uri = qr_data_uri("https://example.com/x")
    assert uri.startswith("data:image/svg+xml;base64,")
    assert b"<svg" in base64.b64decode(uri.split(",", 1)[1])


def test_should_start_existing_bot_mode_without_create_only(rig: Rig) -> None:
    started = rig.client.post("/api/feishu/register/start?mode=existing", headers=ADMIN)
    assert started.status_code == 200
    rig.runner.qr.wait(2)
    assert rig.runner.modes == [False]
    rig.client.post("/api/feishu/register/cancel", headers=ADMIN)


def test_should_default_to_create_mode_and_reject_unknown_mode(rig: Rig) -> None:
    rig.client.post("/api/feishu/register/start", headers=ADMIN)
    rig.runner.qr.wait(2)
    assert rig.runner.modes == [True]
    rig.client.post("/api/feishu/register/cancel", headers=ADMIN)
    assert (
        rig.client.post("/api/feishu/register/start?mode=weird", headers=ADMIN).status_code == 422
    )


# ------------------------------------------------ 手动填写已有机器人的凭证(兜底路径)
def test_should_bind_existing_bot_by_credentials_after_validating_them(rig: Rig) -> None:
    r = rig.client.post(
        "/api/feishu/credentials",
        headers=ADMIN,
        json={
            "app_id": "cli_a1b2c3d4e5f6g7h8",
            "app_secret": "Zk3pQ9wLx7VbN2mTr8YdH5cJf1GsA4uE",
            "owner_open_id": "ou_me",
            "brand": "feishu",
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["bound"], body["app_id"], body["owner_open_id"]) == (
        True,
        "cli_a1b2c3d4e5f6g7h8",
        "ou_me",
    )
    assert "Zk3pQ9wLx7VbN2mTr8YdH5cJf1GsA4uE" not in r.text
    saved = rig.store.get()
    assert saved is not None and saved.app_secret == "Zk3pQ9wLx7VbN2mTr8YdH5cJf1GsA4uE"
    wait_for(lambda: rig.gw.started == ["cli_a1b2c3d4e5f6g7h8"])


def test_should_reject_invalid_credentials_without_saving(rig: Rig) -> None:
    rig.svc._check_credentials = lambda *a: (_ for _ in ()).throw(RuntimeError("app_id is invalid"))  # type: ignore[assignment]
    r = rig.client.post(
        "/api/feishu/credentials",
        headers=ADMIN,
        json={
            "app_id": "cli_a1b2c3d4e5f6g7h9",
            "app_secret": "Zk3pQ9wLx7VbN2mTr8YdH5cJf1GsA4uE",
            "brand": "feishu",
        },
    )
    assert r.status_code == 422 and "app_id is invalid" in r.text
    assert rig.store.get() is None


def test_should_validate_credential_shape(rig: Rig) -> None:
    for body in (
        {"app_id": "wrong", "app_secret": "s"},
        {"app_id": "cli_ok", "app_secret": ""},
        {"app_id": "cli_ok", "app_secret": "s", "owner_open_id": "not-ou"},
        {"app_id": "cli_ok", "app_secret": "s", "brand": "dingtalk"},
    ):
        assert (
            rig.client.post("/api/feishu/credentials", headers=ADMIN, json=body).status_code == 422
        )


def test_should_pass_existing_app_id_so_qr_goes_straight_to_that_app(rig: Rig) -> None:
    r = rig.client.post(
        "/api/feishu/register/start?mode=existing&app_id=cli_a1b2c3d4e5f6g7h8", headers=ADMIN
    )
    assert r.status_code == 200
    rig.runner.qr.wait(2)
    assert (rig.runner.modes, rig.runner.app_ids) == ([False], ["cli_a1b2c3d4e5f6g7h8"])
    rig.client.post("/api/feishu/register/cancel", headers=ADMIN)


def test_should_reject_malformed_app_id_and_ignore_it_in_create_mode(rig: Rig) -> None:
    bad = rig.client.post("/api/feishu/register/start?mode=existing&app_id=nope", headers=ADMIN)
    assert bad.status_code == 422
    ok = rig.client.post("/api/feishu/register/start?app_id=cli_a1b2c3d4e5f6g7h8", headers=ADMIN)
    assert ok.status_code == 200  # create 模式下 app_id 无意义,忽略而不是报错
    rig.runner.qr.wait(2)
    assert rig.runner.app_ids == [None]
    rig.client.post("/api/feishu/register/cancel", headers=ADMIN)


# ---------------------------------------------------------------- 语音识别自检
def _voice_rig(rig: Rig, transcriber: Any) -> None:
    rig.svc._transcriber = transcriber  # type: ignore[attr-defined]
    rig.svc._sample_audio = lambda: b"OGG"  # type: ignore[attr-defined]
    rig.store.save(
        app_id="cli_a1b2c3d4e5f6g7h8",
        app_secret="s" * 32,
        brand="feishu",
        owner_open_id="ou_o",
        tenant_id=None,
        owner_user_id=None,
    )


def test_should_report_voice_ok_when_a_backend_transcribes(rig: Rig) -> None:
    _voice_rig(rig, lambda audio: "")  # 静音识别出空串也算通:链路是通的
    body = rig.client.post("/api/feishu/voice-check", headers=ADMIN).json()
    assert body["state"] == "ok" and body["hint"] == ""


def test_should_report_quota_with_actionable_hint(rig: Rig) -> None:
    def deny(audio: bytes) -> str:
        raise RuntimeError("飞书语音识别失败:code=99991400 msg=request trigger frequency limit")

    _voice_rig(rig, deny)
    body = rig.client.post("/api/feishu/voice-check", headers=ADMIN).json()
    assert body["state"] == "quota"
    assert "OGW_STT" in body["hint"] and "额度" in body["hint"]
    assert "99991400" not in body["hint"]


def test_should_report_permission_with_grant_url(rig: Rig) -> None:
    url = "https://open.feishu.cn/app/cli_a1b2c3d4e5f6g7h8/auth?q=speech_to_text:speech&op_from=openapi"

    def deny(audio: bytes) -> str:
        raise RuntimeError(f"code=99991672 Access denied {url}")

    _voice_rig(rig, deny)
    body = rig.client.post("/api/feishu/voice-check", headers=ADMIN).json()
    assert body["state"] == "permission" and body["permission_url"].startswith(url[:40])


def test_should_require_binding_and_admin_for_voice_check(rig: Rig) -> None:
    assert rig.client.post("/api/feishu/voice-check").status_code == 401
    assert rig.client.post("/api/feishu/voice-check", headers=ADMIN).status_code == 404
