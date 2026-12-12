"""独立评审整改的回归测试:SSRF 地址段、注册状态机异常、下载上限等。"""

from __future__ import annotations

import asyncio
import ipaddress

import httpx
import pytest

from infrastructure.cred_probe_config import _is_blocked
from modules.dingtalk.application.registration_service import RegistrationService, RegState
from modules.dingtalk.domain.registration import PollResult, RegistrationTicket
from modules.dingtalk.infrastructure.transport import HttpDingtalkTransport


@pytest.mark.parametrize(
    "address",
    [
        "100.100.100.200",
        "100.64.0.1",
        "169.254.169.254",
        "127.0.0.1",
        "10.0.0.5",
        "::1",
        "::ffff:127.0.0.1",
        "::ffff:100.100.100.200",
        "fd00::1",
        "224.0.0.1",
    ],
)
def test_should_block_internal_and_cloud_metadata_addresses(address: str) -> None:
    assert _is_blocked(ipaddress.ip_address(address)) is True


@pytest.mark.parametrize("address", ["8.8.8.8", "1.1.1.1", "2606:4700:4700::1111"])
def test_should_allow_public_addresses(address: str) -> None:
    assert _is_blocked(ipaddress.ip_address(address)) is False


class OkClient:
    def __init__(self) -> None:
        self.begun = 0

    async def begin(self) -> RegistrationTicket:
        self.begun += 1
        await asyncio.sleep(0.02)
        return RegistrationTicket("dev", "https://x", 600, 0)

    async def poll(self, device_code: str) -> PollResult:
        return PollResult("SUCCESS", client_id="dingnew", client_secret="secret-value")


class ExplodingStore:
    def save(self, **_: object) -> object:
        raise RuntimeError("disk full")


async def test_should_end_in_error_state_when_saving_the_binding_fails() -> None:
    async def on_bound(_: object) -> None: ...

    svc = RegistrationService(
        OkClient(), ExplodingStore(), on_bound, sleep=lambda _s: asyncio.sleep(0)
    )  # type: ignore[arg-type]
    await svc.start(tenant_id=None, owner_user_id=None)
    for _ in range(100):
        if svc.status().state is not RegState.waiting:
            break
        await asyncio.sleep(0.01)
    assert svc.status().state is RegState.error and "保存" in svc.status().error


async def test_should_create_a_single_poll_task_for_concurrent_starts() -> None:
    client = OkClient()

    async def on_bound(_: object) -> None: ...

    class Store:
        def save(self, **_: object) -> object:
            return type("B", (), {"client_id": "dingnew"})()

    svc = RegistrationService(client, Store(), on_bound, sleep=lambda _s: asyncio.sleep(0.5))  # type: ignore[arg-type]
    await asyncio.gather(*(svc.start(tenant_id=None, owner_user_id=None) for _ in range(3)))
    assert client.begun == 1
    await svc.cancel()


async def test_should_abort_oversize_downloads_without_buffering_everything() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.host == "api.dingtalk.com" and req.url.path.endswith("accessToken"):
            return httpx.Response(200, json={"accessToken": "T", "expireIn": 7200})
        if req.url.path.endswith("messageFiles/download"):
            return httpx.Response(200, json={"downloadUrl": "https://dl.example.com/big"})
        return httpx.Response(200, content=b"x" * 2048)

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    transport = HttpDingtalkTransport("bot", "secret", http=http, max_download_bytes=1024)
    with pytest.raises(RuntimeError, match="超过"):
        await transport.download("code")


# ---------------------------------------------------------------- 项目级串行(S1)
class _SharedProjects:
    """任何 sender 都落到同一个项目:模拟多个 IM 端点共用所有者的「默认」项目。"""

    def __init__(self) -> None:
        from domain.project import Project

        self._p = Project(id=1, sender="", name="默认", cwd="/w/1")

    def ensure_default(self, sender: str):
        return self._p

    def projects_of(self, sender: str):
        return [self._p]


class _GaugedClaude:
    def __init__(self) -> None:
        self.running = 0
        self.max_running = 0

    def is_busy(self, session_id: str) -> bool:
        return False

    async def run(self, prompt: str, session_id: str | None = None, **kw: object):
        from application.ports import ClaudeResult

        self.running += 1
        self.max_running = max(self.max_running, self.running)
        await asyncio.sleep(0.05)
        self.running -= 1
        return ClaudeResult(text="好", session_id="cc-1")


async def test_should_serialize_runs_of_endpoints_sharing_one_project() -> None:
    from test_process_message import (
        FakeLedger,
        FakeModels,
        FakeReplier,
        FakeSessions,
        FakeSharer,
        make_msg,
    )

    from application.process_message import ProcessMessage
    from domain.reply_policy import ReplyPolicy

    claude, replier = _GaugedClaude(), FakeReplier()
    uc = ProcessMessage(
        policy=ReplyPolicy(max_chars=100, head_chars=20),
        claude=claude,  # type: ignore[arg-type]
        replier=replier,
        sharer=FakeSharer(),
        ledger=FakeLedger(),
        projects=_SharedProjects(),
        sessions=FakeSessions(),
        models=FakeModels(),  # type: ignore[arg-type]
        reply_session_tag=False,
    )
    await asyncio.gather(
        uc.execute(make_msg("a", sender="feishu:oc_1")),
        uc.execute(make_msg("b", sender="dingtalk:g:c1")),
    )
    assert claude.max_running == 1  # 同一项目同一时刻只跑一个 CC
    assert any("排队" in text for text in replier.replies)  # 后到的那条被告知在排队
