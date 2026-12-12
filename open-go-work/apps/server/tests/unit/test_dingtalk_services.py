"""钉钉应用层:扫码状态机、入站服务(去重/授权/语音/附件/节流)、回复器。全部用异步假对象。"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from domain.message import InboundMessage
from infrastructure.db import make_engine
from modules.dingtalk.application.inbound_service import DingtalkInboundService
from modules.dingtalk.application.registration_service import RegistrationService, RegState
from modules.dingtalk.application.replier import DingtalkReplier, split_text
from modules.dingtalk.domain.binding import DingtalkBinding
from modules.dingtalk.domain.errors import ReplyUnavailable
from modules.dingtalk.domain.policy import GroupScope
from modules.dingtalk.domain.registration import PollResult, RegistrationTicket
from modules.dingtalk.infrastructure.store import SqliteDingtalkStore


# ---------------------------------------------------------------- 扫码状态机
class FakeRegClient:
    def __init__(self, polls: list[PollResult | Exception], expires_in: int = 600) -> None:
        self.polls = polls
        self.ticket = RegistrationTicket(
            "dev-code", "https://open-dev.dingtalk.com/x?user_code=AB", expires_in, 0
        )
        self.begun = 0
        self.poll_calls = 0

    async def begin(self) -> RegistrationTicket:
        self.begun += 1
        return self.ticket

    async def poll(self, device_code: str) -> PollResult:
        self.poll_calls += 1
        item = self.polls.pop(0) if len(self.polls) > 1 else self.polls[0]
        if isinstance(item, Exception):
            raise item
        return item


@pytest.fixture()
def store(tmp_path: Path) -> SqliteDingtalkStore:
    return SqliteDingtalkStore(make_engine(f"sqlite:///{tmp_path}/d.db"))


WAIT = PollResult("WAITING")
OK = PollResult("SUCCESS", client_id="dingnew", client_secret="the-secret")


async def settle(svc: RegistrationService, want: RegState, tries: int = 200) -> None:
    for _ in range(tries):
        if svc.status().state is want:
            return
        await asyncio.sleep(0.005)
    raise AssertionError(f"state {svc.status().state}, wanted {want}")


async def test_should_expose_qr_then_bind_and_persist_on_success(
    store: SqliteDingtalkStore,
) -> None:
    bound: list[DingtalkBinding] = []

    async def on_bound(b: DingtalkBinding) -> None:
        bound.append(b)

    svc = RegistrationService(
        FakeRegClient([WAIT, WAIT, OK]), store, on_bound=on_bound, sleep=lambda s: asyncio.sleep(0)
    )
    snap = await svc.start(tenant_id=3, owner_user_id=9)
    assert (
        snap.state is RegState.waiting
        and snap.qr_url == "https://open-dev.dingtalk.com/x?user_code=AB"
    )
    await settle(svc, RegState.bound)
    saved = store.get()
    assert saved is not None and (saved.client_id, saved.tenant_id, saved.owner_user_id) == (
        "dingnew",
        3,
        9,
    )
    assert bound == [saved]


@pytest.mark.parametrize(
    ("poll", "state"),
    [
        (PollResult("FAIL", fail_reason="user rejected"), RegState.failed),
        (PollResult("EXPIRED"), RegState.expired),
    ],
)
async def test_should_map_terminal_poll_statuses(
    store: SqliteDingtalkStore, poll: PollResult, state: RegState
) -> None:
    svc = RegistrationService(
        FakeRegClient([poll]),
        store,
        on_bound=lambda b: asyncio.sleep(0),
        sleep=lambda s: asyncio.sleep(0),
    )
    await svc.start(tenant_id=None, owner_user_id=None)
    await settle(svc, state)
    assert store.get() is None
    if state is RegState.failed:
        assert "user rejected" in svc.status().error


async def test_should_tolerate_transient_poll_errors_then_succeed(
    store: SqliteDingtalkStore,
) -> None:
    client = FakeRegClient([OSError("net"), PollResult("UNKNOWN"), OK])
    svc = RegistrationService(
        client, store, on_bound=lambda b: asyncio.sleep(0), sleep=lambda s: asyncio.sleep(0)
    )
    await svc.start(tenant_id=None, owner_user_id=None)
    await settle(svc, RegState.bound)
    assert client.poll_calls == 3


async def test_should_give_up_after_expiry_window(store: SqliteDingtalkStore) -> None:
    clock = {"t": 0.0}

    async def tick(seconds: float) -> None:
        clock["t"] += 400  # 每次轮询间隔「流逝」400 秒,很快越过 600 秒有效期
        await asyncio.sleep(0)

    svc = RegistrationService(
        FakeRegClient([WAIT]),
        store,
        on_bound=lambda b: asyncio.sleep(0),
        sleep=tick,
        clock=lambda: clock["t"],
    )
    await svc.start(tenant_id=None, owner_user_id=None)
    await settle(svc, RegState.expired)


async def test_should_not_start_twice_and_allow_cancel(store: SqliteDingtalkStore) -> None:
    client = FakeRegClient([WAIT])
    svc = RegistrationService(
        client, store, on_bound=lambda b: asyncio.sleep(0), sleep=lambda s: asyncio.sleep(0.001)
    )
    await svc.start(tenant_id=None, owner_user_id=None)
    again = await svc.start(tenant_id=None, owner_user_id=None)
    assert client.begun == 1 and again.state is RegState.waiting
    snap = await svc.cancel()
    assert snap.state is RegState.idle and store.get() is None


async def test_should_report_error_when_begin_fails(store: SqliteDingtalkStore) -> None:
    class Boom(FakeRegClient):
        async def begin(self) -> RegistrationTicket:
            raise RuntimeError("init failed")

    svc = RegistrationService(
        Boom([WAIT]), store, on_bound=lambda b: asyncio.sleep(0), sleep=lambda s: asyncio.sleep(0)
    )
    snap = await svc.start(tenant_id=None, owner_user_id=None)
    assert snap.state is RegState.error and "init failed" in snap.error


# ---------------------------------------------------------------- 入站服务
class FakeTransport:
    def __init__(self) -> None:
        self.replies: list[tuple[str, str]] = []
        self.sent: list[tuple[str, str]] = []
        self.thinking: list[str] = []
        self.cleared: list[str] = []
        self.remembered: list[Any] = []
        self.downloads: dict[str, bytes | Exception] = {}
        self.reply_fails = False

    def remember(self, ctx: Any) -> None:
        self.remembered.append(ctx)

    async def reply(self, message_id: str, text: str) -> None:
        if self.reply_fails:
            raise ReplyUnavailable("webhook expired")
        self.replies.append((message_id, text))

    async def send_text(self, target: str, text: str) -> None:
        self.sent.append((target, text))

    async def download(self, download_code: str) -> bytes:
        item = self.downloads.get(download_code, b"")
        if isinstance(item, Exception):
            raise item
        return item

    async def add_thinking(self, message_id: str) -> bool:
        self.thinking.append(message_id)
        return True

    async def remove_thinking(self, message_id: str) -> None:
        self.cleared.append(message_id)


def binding(
    scope: GroupScope = GroupScope.everyone, allow: tuple[str, ...] = ()
) -> DingtalkBinding:
    from datetime import UTC, datetime

    return DingtalkBinding(
        id=1,
        client_id="dingbot",
        client_secret="s",
        tenant_id=3,
        owner_user_id=9,
        group_scope=scope,
        allowlist=allow,
        created_at=datetime.now(UTC),
    )


def ev(
    *,
    conv: str = "2",
    text: str = "@bot 做个事",
    sender: str = "staff1",
    mid: str = "m1",
    msgtype: str = "text",
    content: dict[str, Any] | None = None,
    at: bool = True,
    cid: str = "cidG",
) -> dict[str, Any]:
    d: dict[str, Any] = {
        "msgId": mid,
        "conversationId": cid,
        "conversationType": conv,
        "msgtype": msgtype,
        "senderStaffId": sender,
        "senderNick": "小王",
        "robotCode": "dingbot",
        "isInAtList": at,
        "sessionWebhook": "https://oapi.dingtalk.com/robot/sendBySession?session=x",
        "sessionWebhookExpiredTime": 4102444800000,
    }
    if msgtype == "text":
        d["text"] = {"content": text}
    if content is not None:
        d["content"] = content
    return d


class Rig:
    def __init__(self, tmp_path: Path, b: DingtalkBinding | None) -> None:
        self.transport = FakeTransport()
        self.emitted: list[InboundMessage] = []
        self.claimed: list[tuple[str, int | None, int | None]] = []
        self.now = 1000.0
        self.svc = DingtalkInboundService(
            get_binding=lambda: b,
            get_transport=lambda: self.transport,
            emit=self.emitted.append,
            claim_ownership=lambda s, t, o: self.claimed.append((s, t, o)),
            upload_root=tmp_path / "up",
            clock=lambda: self.now,
            deny_cooldown_sec=600,
            max_attachment_bytes=1024,
        )


async def test_should_emit_group_message_with_typed_sender_key(tmp_path: Path) -> None:
    rig = Rig(tmp_path, binding())
    assert await rig.svc.handle(ev()) == "emitted"
    m = rig.emitted[0]
    assert (m.channel, m.sender, m.text, m.context_token) == (
        "dingtalk",
        "dingtalk:g:cidG",
        "做个事",
        "m1",
    )
    assert (m.is_group, m.group_id) == (True, "cidG")
    assert rig.claimed == [("dingtalk:g:cidG", 3, 9)]
    assert rig.transport.remembered and rig.transport.remembered[0].message_id == "m1"


async def test_should_key_single_chats_by_staff_id(tmp_path: Path) -> None:
    rig = Rig(tmp_path, binding())
    await rig.svc.handle(ev(conv="1", text="你好", at=False))
    assert rig.emitted[0].sender == "dingtalk:u:staff1" and rig.emitted[0].is_group is False


async def test_should_drop_duplicates_and_unbound_and_garbage(tmp_path: Path) -> None:
    rig = Rig(tmp_path, binding())
    assert await rig.svc.handle(ev()) == "emitted"
    assert await rig.svc.handle(ev()) == "duplicate"
    assert await rig.svc.handle({"x": 1}) == "invalid"
    assert await Rig(tmp_path, None).svc.handle(ev()) == "unbound"


async def test_should_ignore_group_message_without_at_silently(tmp_path: Path) -> None:
    rig = Rig(tmp_path, binding())
    assert await rig.svc.handle(ev(at=False)) == "ignored"
    assert rig.emitted == [] and rig.transport.replies == []


async def test_should_deny_stranger_with_their_staff_id_once_per_cooldown(tmp_path: Path) -> None:
    rig = Rig(tmp_path, binding(GroupScope.allowlist, ("staff_ok",)))
    assert await rig.svc.handle(ev(mid="a", sender="stranger")) == "denied"
    assert await rig.svc.handle(ev(mid="b", sender="stranger")) == "denied"
    assert len(rig.transport.replies) == 1
    text = rig.transport.replies[0][1]
    assert "无权限" in text and "stranger" in text  # 带上对方 ID,管理员可直接复制进白名单
    rig.now += 601
    await rig.svc.handle(ev(mid="c", sender="stranger"))
    assert len(rig.transport.replies) == 2 and rig.emitted == []
    assert await rig.svc.handle(ev(mid="d", sender="staff_ok")) == "emitted"


async def test_should_use_recognition_for_voice_and_echo_it(tmp_path: Path) -> None:
    rig = Rig(tmp_path, binding())
    out = await rig.svc.handle(
        ev(conv="1", msgtype="audio", content={"recognition": "帮我查订单", "downloadCode": "d"})
    )
    assert out == "emitted"
    m = rig.emitted[0]
    assert (m.text, m.is_voice) == ("帮我查订单", True)
    assert any("帮我查订单" in t for _, t in rig.transport.replies)


async def test_should_ask_to_resend_when_voice_has_no_transcript(tmp_path: Path) -> None:
    rig = Rig(tmp_path, binding())
    out = await rig.svc.handle(ev(conv="1", msgtype="audio", content={"downloadCode": "d"}))
    assert out == "voice_empty" and rig.emitted == []
    assert "没听清" in rig.transport.replies[0][1]


async def test_should_save_attachment_absolute_under_upload_root(tmp_path: Path) -> None:
    rig = Rig(tmp_path, binding())
    rig.transport.downloads["dc"] = b"\x89PNG\r\n" + b"x" * 8
    out = await rig.svc.handle(ev(conv="1", msgtype="picture", content={"downloadCode": "dc"}))
    assert out == "emitted"
    path = Path(rig.emitted[0].attachments[0])
    assert path.is_absolute() and path.is_relative_to((tmp_path / "up").resolve())
    assert path.suffix == ".png" and path.read_bytes().startswith(b"\x89PNG")


async def test_should_tell_user_when_attachment_fails_or_is_too_big(tmp_path: Path) -> None:
    rig = Rig(tmp_path, binding())
    rig.transport.downloads["bad"] = RuntimeError("403")
    rig.transport.downloads["big"] = b"x" * 2048
    for code in ("bad", "big", "missing"):
        out = await rig.svc.handle(
            ev(
                conv="1",
                msgtype="file",
                mid=code,
                content={"downloadCode": code, "fileName": "a.bin"},
            )
        )
        assert out == "attachment_failed"
    assert rig.emitted == [] and len(rig.transport.replies) == 3
    assert all("附件" in t for _, t in rig.transport.replies)


# ---------------------------------------------------------------- 回复器
def test_should_split_long_text_on_line_boundaries() -> None:
    text = "\n".join(["一二三四五"] * 10)
    parts = split_text(text, limit=20)
    assert all(len(p) <= 20 for p in parts) and "\n".join(parts) == text
    assert split_text("a" * 50, limit=20) == ["a" * 20, "a" * 20, "a" * 10]
    assert split_text("你好", limit=100) == ["你好"]


def _msg(sender: str = "dingtalk:g:cidG") -> InboundMessage:
    return InboundMessage(sender=sender, text="x", context_token="m1", channel="dingtalk")


async def test_should_think_then_reply_and_clear_thinking() -> None:
    t = FakeTransport()
    r = DingtalkReplier(lambda: t)
    await r.typing(_msg())
    await r.reply(_msg(), "完成")
    assert (t.thinking, t.replies, t.cleared) == (["m1"], [("m1", "完成")], ["m1"])
    assert r.channel == "dingtalk"


async def test_should_fall_back_to_proactive_send_when_webhook_is_gone() -> None:
    t = FakeTransport()
    t.reply_fails = True
    await DingtalkReplier(lambda: t).reply(_msg("dingtalk:u:staff1"), "迟到的回复")
    assert t.sent == [("u:staff1", "迟到的回复")] and t.replies == []


async def test_should_clear_thinking_even_when_everything_fails() -> None:
    class Dead(FakeTransport):
        async def reply(self, message_id: str, text: str) -> None:
            raise ReplyUnavailable("gone")

        async def send_text(self, target: str, text: str) -> None:
            raise RuntimeError("api down")

    t = Dead()
    r = DingtalkReplier(lambda: t)
    await r.typing(_msg())
    with pytest.raises(RuntimeError, match="api down"):
        await r.reply(_msg(), "x")
    assert t.cleared == ["m1"]


async def test_should_fail_clearly_without_transport() -> None:
    with pytest.raises(RuntimeError, match="钉钉"):
        await DingtalkReplier(lambda: None).reply(_msg(), "x")


async def test_should_reply_unsupported_and_not_forward_unknown_message_types(
    tmp_path: Path,
) -> None:
    rig = Rig(tmp_path, binding())
    out = await rig.svc.handle(ev(conv="1", msgtype="video", content={"downloadCode": "v"}))
    assert out == "unsupported" and rig.emitted == []
    assert "video" in rig.transport.replies[0][1]


async def test_should_bound_the_deny_cooldown_table(tmp_path: Path) -> None:
    rig = Rig(tmp_path, binding(GroupScope.allowlist, ("staff_ok",)))
    rig.svc._max_denied_entries = 3  # type: ignore[attr-defined]
    for i in range(10):
        await rig.svc.handle(ev(mid=f"m{i}", conv="2", sender=f"s{i}", cid=f"cid{i}"))
    assert len(rig.svc._denied_at) <= 3  # type: ignore[attr-defined]


async def test_should_prune_old_attachments_of_the_same_conversation(tmp_path: Path) -> None:
    import os

    rig = Rig(tmp_path, binding())
    rig.transport.downloads = {"c1": b"abc", "c2": b"def"}
    await rig.svc.handle(
        ev(conv="1", msgtype="file", content={"downloadCode": "c1", "fileName": "a.txt"}, mid="f1")
    )
    saved = next((tmp_path / "up").rglob("*a.txt"))
    old = rig.now - 8 * 24 * 3600
    os.utime(saved, (old, old))
    await rig.svc.handle(
        ev(conv="1", msgtype="file", content={"downloadCode": "c2", "fileName": "b.txt"}, mid="f2")
    )
    assert not saved.exists()  # 超过保留期的旧附件被清掉
    assert any((tmp_path / "up").rglob("*b.txt"))
