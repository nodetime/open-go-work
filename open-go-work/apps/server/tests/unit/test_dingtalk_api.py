"""钉钉门面服务 + HTTP 接口:真实仓储 + 假的注册客户端/网关/凭证校验。"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from config import Settings
from infrastructure.db import make_engine
from modules.dingtalk import DingtalkService, dingtalk_router
from modules.dingtalk.domain.binding import DingtalkBinding
from modules.dingtalk.domain.registration import PollResult, RegistrationTicket
from modules.dingtalk.infrastructure.store import SqliteDingtalkStore

ADMIN = {"x-admin-key": "k"}
URL = "https://open-dev.dingtalk.com/openapp/registration/openClaw?user_code=AB-CD"


class FakeRegClient:
    def __init__(self) -> None:
        self.release = asyncio.Event()
        self.begun = 0

    async def begin(self) -> RegistrationTicket:
        self.begun += 1
        return RegistrationTicket("dev", URL, 600, 0)

    async def poll(self, device_code: str) -> PollResult:
        if self.release.is_set():
            return PollResult("SUCCESS", client_id="dingnew", client_secret="the-secret-value")
        return PollResult("WAITING")


class FakeGateway:
    def __init__(self) -> None:
        self.started: list[str] = []
        self.stopped = 0
        self.state = "stopped"
        self.last_error = ""

    async def start(self, binding: DingtalkBinding) -> object:
        self.started.append(binding.client_id)
        self.state = "connected"
        return object()

    async def stop(self) -> None:
        self.stopped += 1
        self.state = "stopped"

    def transport(self) -> object | None:
        return object() if self.state == "connected" else None


class Rig:
    def __init__(
        self,
        client: TestClient,
        svc: DingtalkService,
        reg: FakeRegClient,
        gw: FakeGateway,
        store: SqliteDingtalkStore,
        loop: asyncio.AbstractEventLoop,
    ) -> None:
        self.client, self.svc, self.reg, self.gw, self.store, self.loop = (
            client,
            svc,
            reg,
            gw,
            store,
            loop,
        )

    def get(self, path: str) -> Any:
        return self.client.get(path, headers=ADMIN)

    def run(self, coro: Any) -> Any:
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(5)


@pytest.fixture()
def rig(tmp_path: Path) -> Iterator[Rig]:
    import threading

    store = SqliteDingtalkStore(make_engine(f"sqlite:///{tmp_path}/d.db"))
    reg, gw = FakeRegClient(), FakeGateway()
    loop = asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, daemon=True).start()

    async def build() -> DingtalkService:
        async def checker(client_id: str, secret: str) -> None:
            if secret == "bad-secret-value":
                raise RuntimeError("clientSecret 不正确")

        return DingtalkService(
            store=store,
            registration_client=reg,
            gateway=gw,
            credential_checker=checker,
            poll_sleep=lambda s: asyncio.sleep(0.01),
        )

    svc = asyncio.run_coroutine_threadsafe(build(), loop).result(5)
    app = FastAPI()
    app.include_router(dingtalk_router)
    app.state.settings = Settings(_env_file=None, admin_key="k")
    app.state.dingtalk = svc
    # 路由在 TestClient 的线程循环里跑,服务的任务也要在同一循环里:让服务取「当前运行循环」
    with TestClient(app) as client:
        yield Rig(client, svc, reg, gw, store, loop)
    loop.call_soon_threadsafe(loop.stop)


def test_should_require_admin_key(rig: Rig) -> None:
    for method, path in (
        ("get", "/api/dingtalk"),
        ("post", "/api/dingtalk/register/start"),
        ("delete", "/api/dingtalk"),
    ):
        assert getattr(rig.client, method)(path).status_code == 401
    # 带合法请求体才能越过参数校验走到鉴权
    body = {"client_id": "dingexisting12345", "client_secret": "good-secret-value"}
    assert rig.client.post("/api/dingtalk/credentials", json=body).status_code == 401


def test_should_report_unbound_initially(rig: Rig) -> None:
    body = rig.get("/api/dingtalk").json()
    assert body["bound"] is False and body["group_scope"] == "everyone"


def test_should_start_registration_and_expose_qr_without_leaking_secrets(rig: Rig) -> None:
    started = rig.client.post("/api/dingtalk/register/start", headers=ADMIN).json()
    assert started["state"] == "waiting" and started["qr_url"] == URL
    assert started["qr_image"].startswith("data:image/svg+xml;base64,")
    again = rig.client.post("/api/dingtalk/register/start", headers=ADMIN).json()
    assert again["qr_url"] == URL and rig.reg.begun == 1  # 重复发起不重新生成
    rig.client.post("/api/dingtalk/register/cancel", headers=ADMIN)


def test_should_bind_after_scan_and_connect_without_leaking_secret(rig: Rig) -> None:
    rig.client.post("/api/dingtalk/register/start", headers=ADMIN)
    rig.loop.call_soon_threadsafe(rig.reg.release.set)
    for _ in range(100):
        if rig.get("/api/dingtalk/register/status").json()["state"] == "bound":
            break
        import time

        time.sleep(0.02)
    assert rig.get("/api/dingtalk/register/status").json()["state"] == "bound"
    info = rig.get("/api/dingtalk")
    assert info.json()["bound"] is True and info.json()["client_id"] == "dingnew"
    assert "the-secret-value" not in info.text
    assert rig.gw.started == ["dingnew"]  # 绑定后自动拉起长连接


def test_should_cancel_registration(rig: Rig) -> None:
    rig.client.post("/api/dingtalk/register/start", headers=ADMIN)
    assert rig.client.post("/api/dingtalk/register/cancel", headers=ADMIN).json()["state"] == "idle"
    assert rig.store.get() is None


def test_should_update_policy_and_validate_ids(rig: Rig) -> None:
    rig.store.save(client_id="dingx", client_secret="s" * 12, tenant_id=None, owner_user_id=None)
    ok = rig.client.patch(
        "/api/dingtalk/policy",
        headers=ADMIN,
        json={"group_scope": "allowlist", "allowlist": ["staff1", "staff2", "staff1"]},
    )
    assert ok.status_code == 200 and ok.json()["allowlist"] == ["staff1", "staff2"]
    for bad in (["has space"], ["x" * 100], ["中文"]):
        r = rig.client.patch(
            "/api/dingtalk/policy",
            headers=ADMIN,
            json={"group_scope": "allowlist", "allowlist": bad},
        )
        assert r.status_code == 422
    assert (
        rig.client.patch(
            "/api/dingtalk/policy", headers=ADMIN, json={"group_scope": "nobody", "allowlist": []}
        ).status_code
        == 422
    )


def test_should_404_policy_update_when_unbound(rig: Rig) -> None:
    r = rig.client.patch(
        "/api/dingtalk/policy", headers=ADMIN, json={"group_scope": "everyone", "allowlist": []}
    )
    assert r.status_code == 404


def test_should_bind_existing_app_by_credentials_after_validating(rig: Rig) -> None:
    r = rig.client.post(
        "/api/dingtalk/credentials",
        headers=ADMIN,
        json={"client_id": "dingexisting12345", "client_secret": "good-secret-value"},
    )
    assert r.status_code == 200 and r.json()["client_id"] == "dingexisting12345"
    assert "good-secret-value" not in r.text
    saved = rig.store.get()
    assert saved is not None and saved.client_secret == "good-secret-value"
    assert rig.gw.started == ["dingexisting12345"]


def test_should_reject_wrong_credentials_without_saving(rig: Rig) -> None:
    r = rig.client.post(
        "/api/dingtalk/credentials",
        headers=ADMIN,
        json={"client_id": "dingexisting12345", "client_secret": "bad-secret-value"},
    )
    assert r.status_code == 422 and "clientSecret 不正确" in r.text
    assert rig.store.get() is None and rig.gw.started == []


@pytest.mark.parametrize(
    "body",
    [
        {"client_id": "x", "client_secret": "long-enough-secret"},
        {"client_id": "dingexisting12345", "client_secret": ""},
        {"client_id": "bad id!", "client_secret": "long-enough-secret"},
    ],
)
def test_should_validate_credential_shape(rig: Rig, body: dict) -> None:
    assert rig.client.post("/api/dingtalk/credentials", headers=ADMIN, json=body).status_code == 422


def test_should_unbind_stop_connection_and_clear(rig: Rig) -> None:
    rig.store.save(client_id="dingx", client_secret="s" * 12, tenant_id=None, owner_user_id=None)
    assert rig.client.delete("/api/dingtalk", headers=ADMIN).json() == {"ok": True}
    assert rig.store.get() is None and rig.gw.stopped >= 1
    assert rig.get("/api/dingtalk").json()["bound"] is False


def test_should_connect_existing_binding_on_startup(rig: Rig) -> None:
    rig.store.save(client_id="dingold", client_secret="s" * 12, tenant_id=None, owner_user_id=None)
    rig.run(rig.svc.start_if_bound())
    assert rig.gw.started == ["dingold"]
    assert rig.get("/api/dingtalk").json()["connection"] == "connected"
