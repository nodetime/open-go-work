"""飞书应用层:扫码状态机、入站服务(去重/授权/附件/节流)、回复器分段。"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from domain.message import InboundMessage
from infrastructure.db import make_engine
from modules.feishu.application.inbound_service import FeishuInboundService
from modules.feishu.application.registration_service import RegistrationService, RegState
from modules.feishu.application.replier import FeishuReplier, split_text
from modules.feishu.domain.binding import FeishuBinding
from modules.feishu.domain.errors import RegistrationDenied, RegistrationExpired, RegistrationFailed
from modules.feishu.domain.policy import GroupScope
from modules.feishu.domain.registration import RegistrationResult
from modules.feishu.infrastructure.store import SqliteFeishuStore

BOT = "ou_bot"


# ---------------------------------------------------------------- 扫码状态机
class FakeRunner:
    def __init__(
        self,
        *,
        result: RegistrationResult | None = None,
        error: Exception | None = None,
        block: bool = False,
    ) -> None:
        self.result, self.error, self.block = result, error, block
        self.released = threading.Event()
        self.qr_shown = threading.Event()
        self.create_only_seen: bool | None = None
        self.app_id_seen: str | None = "unset"

    def run(
        self,
        on_qr: Any,
        cancel: threading.Event,
        create_only: bool = True,
        app_id: str | None = None,
    ) -> RegistrationResult:
        self.create_only_seen = create_only
        self.app_id_seen = app_id
        on_qr("https://accounts.feishu.cn/qr?x=1", 600)
        self.qr_shown.set()
        if self.block:
            while not cancel.is_set():
                time.sleep(0.01)
            raise RegistrationFailed("cancelled")
        if self.error:
            raise self.error
        assert self.result is not None
        return self.result


def wait_state(svc: RegistrationService, want: RegState, timeout: float = 3.0) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if svc.status().state is want:
            return
        time.sleep(0.01)
    raise AssertionError(f"state {svc.status().state}, wanted {want}")


@pytest.fixture()
def store(tmp_path: Path) -> SqliteFeishuStore:
    return SqliteFeishuStore(make_engine(f"sqlite:///{tmp_path}/f.db"))


OK = RegistrationResult(
    client_id="cli_new", client_secret="sec", open_id="ou_owner", brand="feishu"
)


def test_should_expose_qr_then_bind_and_persist_when_user_confirms(
    store: SqliteFeishuStore,
) -> None:
    bound: list[FeishuBinding] = []
    svc = RegistrationService(FakeRunner(result=OK), store, on_bound=bound.append)
    snap = svc.start(tenant_id=3, owner_user_id=9)
    assert snap.state in (RegState.waiting, RegState.bound)
    wait_state(svc, RegState.bound)
    saved = store.get()
    assert saved is not None and (saved.app_id, saved.owner_open_id, saved.tenant_id) == (
        "cli_new",
        "ou_owner",
        3,
    )
    assert bound == [saved]


def test_should_report_waiting_with_qr_url_while_runner_is_blocked(
    store: SqliteFeishuStore,
) -> None:
    runner = FakeRunner(block=True)
    svc = RegistrationService(runner, store, on_bound=lambda b: None)
    svc.start(tenant_id=None, owner_user_id=None)
    assert runner.qr_shown.wait(2)
    snap = svc.status()
    assert (snap.state, snap.qr_url, snap.expires_in) == (
        RegState.waiting,
        "https://accounts.feishu.cn/qr?x=1",
        600,
    )
    svc.cancel()
    wait_state(svc, RegState.idle)
    assert store.get() is None


@pytest.mark.parametrize(
    ("error", "state"),
    [
        (RegistrationDenied(), RegState.denied),
        (RegistrationExpired(), RegState.expired),
        (RegistrationFailed("boom"), RegState.error),
    ],
)
def test_should_map_runner_errors_to_states_without_binding(
    store: SqliteFeishuStore, error: Exception, state: RegState
) -> None:
    svc = RegistrationService(FakeRunner(error=error), store, on_bound=lambda b: None)
    svc.start(tenant_id=None, owner_user_id=None)
    wait_state(svc, state)
    assert store.get() is None


def test_should_not_start_second_run_while_one_is_waiting(store: SqliteFeishuStore) -> None:
    runner = FakeRunner(block=True)
    svc = RegistrationService(runner, store, on_bound=lambda b: None)
    svc.start(tenant_id=None, owner_user_id=None)
    runner.qr_shown.wait(2)
    first = svc.status().qr_url
    assert svc.start(tenant_id=None, owner_user_id=None).qr_url == first
    svc.cancel()


# ---------------------------------------------------------------- 入站服务
class FakeTransport:
    def __init__(self) -> None:
        self.replies: list[tuple[str, str]] = []
        self.reactions: list[tuple[str, str]] = []
        self.removed: list[tuple[str, str]] = []
        self.downloads: dict[str, bytes | None] = {}

    def bot_open_id(self) -> str:
        return BOT

    def reply(self, message_id: str, text: str) -> None:
        self.replies.append((message_id, text))

    def add_reaction(self, message_id: str, emoji: str) -> str | None:
        self.reactions.append((message_id, emoji))
        return f"r-{message_id}"

    def remove_reaction(self, message_id: str, reaction_id: str) -> None:
        self.removed.append((message_id, reaction_id))

    def download(self, message_id: str, kind: str, key: str) -> bytes | None:
        return self.downloads.get(key)


def binding(scope: GroupScope = GroupScope.everyone, allow: tuple[str, ...] = ()) -> FeishuBinding:
    from datetime import UTC, datetime

    return FeishuBinding(
        id=1,
        app_id="cli_1",
        app_secret="s",
        brand="feishu",
        owner_open_id="ou_owner",
        bot_open_id=BOT,
        tenant_id=3,
        owner_user_id=9,
        group_scope=scope,
        allowlist=allow,
        created_at=datetime.now(UTC),
    )


def ev(
    *,
    chat_type: str = "group",
    text: str = "@_user_1 做个事",
    mentions: bool = True,
    sender: str = "ou_u1",
    mid: str = "om_1",
    msg_type: str = "text",
    content: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "sender": {"sender_id": {"open_id": sender}, "sender_type": "user"},
        "message": {
            "message_id": mid,
            "chat_id": "oc_g",
            "chat_type": chat_type,
            "message_type": msg_type,
            "content": json.dumps(
                content if content is not None else {"text": text}, ensure_ascii=False
            ),
            "mentions": [{"key": "@_user_1", "id": {"open_id": BOT}, "name": "bot"}]
            if mentions
            else [],
        },
    }


class Rig:
    def __init__(self, tmp_path: Path, b: FeishuBinding | None) -> None:
        self.transport = FakeTransport()
        self.emitted: list[InboundMessage] = []
        self.claimed: list[tuple[str, int | None, int | None]] = []
        self.now = 1000.0
        self.svc = FeishuInboundService(
            get_binding=lambda: b,
            get_transport=lambda: self.transport,
            emit=self.emitted.append,
            claim_ownership=lambda s, t, o: self.claimed.append((s, t, o)),
            upload_root=tmp_path / "up",
            clock=lambda: self.now,
            deny_cooldown_sec=600,
            max_attachment_bytes=1024,
        )


async def test_should_emit_inbound_message_with_channel_and_chat_scoped_sender(
    tmp_path: Path,
) -> None:
    rig = Rig(tmp_path, binding())
    assert await rig.svc.handle(ev()) == "emitted"
    m = rig.emitted[0]
    assert (m.channel, m.sender, m.text, m.context_token) == (
        "feishu",
        "feishu:oc_g",
        "做个事",
        "om_1",
    )
    assert (m.is_group, m.group_id) == (True, "oc_g")
    assert rig.claimed == [("feishu:oc_g", 3, 9)]  # 新会话的默认项目挂上绑定者的租户


async def test_should_drop_duplicate_message_ids(tmp_path: Path) -> None:
    rig = Rig(tmp_path, binding())
    assert await rig.svc.handle(ev()) == "emitted"
    assert await rig.svc.handle(ev()) == "duplicate"
    assert len(rig.emitted) == 1


async def test_should_ignore_group_message_without_mention_and_stay_silent(tmp_path: Path) -> None:
    rig = Rig(tmp_path, binding())
    assert await rig.svc.handle(ev(mentions=False, text="随便聊")) == "ignored"
    assert rig.emitted == [] and rig.transport.replies == []


async def test_should_answer_dm_without_mention(tmp_path: Path) -> None:
    rig = Rig(tmp_path, binding())
    assert await rig.svc.handle(ev(chat_type="p2p", mentions=False, text="你好")) == "emitted"


async def test_should_deny_stranger_once_per_cooldown_when_scope_is_allowlist(
    tmp_path: Path,
) -> None:
    rig = Rig(tmp_path, binding(GroupScope.allowlist))
    assert await rig.svc.handle(ev(mid="om_1", sender="ou_x")) == "denied"
    assert await rig.svc.handle(ev(mid="om_2", sender="ou_x")) == "denied"
    assert len(rig.transport.replies) == 1  # 节流:同会话冷却期内只提示一次
    assert "无权限" in rig.transport.replies[0][1]
    rig.now += 601
    await rig.svc.handle(ev(mid="om_3", sender="ou_x"))
    assert len(rig.transport.replies) == 2
    assert rig.emitted == []


async def test_should_allow_owner_and_listed_user_under_allowlist(tmp_path: Path) -> None:
    rig = Rig(tmp_path, binding(GroupScope.allowlist, ("ou_ok",)))
    assert await rig.svc.handle(ev(mid="a", sender="ou_owner")) == "emitted"
    assert await rig.svc.handle(ev(mid="b", sender="ou_ok")) == "emitted"


async def test_should_report_unbound_when_no_binding(tmp_path: Path) -> None:
    rig = Rig(tmp_path, None)
    assert await rig.svc.handle(ev()) == "unbound"


async def test_should_return_invalid_for_malformed_event(tmp_path: Path) -> None:
    rig = Rig(tmp_path, binding())
    assert await rig.svc.handle({"garbage": 1}) == "invalid"


async def test_should_save_attachment_under_upload_root_and_pass_absolute_path(
    tmp_path: Path,
) -> None:
    rig = Rig(tmp_path, binding())
    rig.transport.downloads["img_v3"] = b"\x89PNG\r\n" + b"x" * 10
    out = await rig.svc.handle(
        ev(chat_type="p2p", mentions=False, msg_type="image", content={"image_key": "img_v3"})
    )
    assert out == "emitted"
    path = Path(rig.emitted[0].attachments[0])
    assert path.is_absolute() and path.is_relative_to((tmp_path / "up").resolve())
    assert path.suffix == ".png" and path.read_bytes().startswith(b"\x89PNG")
    assert rig.emitted[0].text == ""


async def test_should_tell_user_when_attachment_cannot_be_fetched(tmp_path: Path) -> None:
    rig = Rig(tmp_path, binding())
    out = await rig.svc.handle(
        ev(
            chat_type="p2p",
            mentions=False,
            msg_type="file",
            content={"file_key": "f1", "file_name": "a.pdf"},
        )
    )
    assert out == "attachment_failed"
    assert rig.emitted == [] and "附件" in rig.transport.replies[0][1]


async def test_should_drop_oversize_attachment(tmp_path: Path) -> None:
    rig = Rig(tmp_path, binding())
    rig.transport.downloads["f1"] = b"x" * 2048
    out = await rig.svc.handle(
        ev(
            chat_type="p2p",
            mentions=False,
            msg_type="file",
            content={"file_key": "f1", "file_name": "big.bin"},
        )
    )
    assert out == "attachment_failed"


# ---------------------------------------------------------------- 回复器
def test_should_split_long_text_on_line_boundaries_within_limit() -> None:
    text = "\n".join(["一二三四五"] * 10)
    parts = split_text(text, limit=20)
    assert all(len(p) <= 20 for p in parts)
    assert "\n".join(parts) == text


def test_should_hard_split_a_single_overlong_line() -> None:
    assert split_text("a" * 50, limit=20) == ["a" * 20, "a" * 20, "a" * 10]


def test_should_return_single_part_when_text_is_short() -> None:
    assert split_text("你好", limit=100) == ["你好"]


async def test_should_react_on_typing_and_clear_reaction_on_reply() -> None:
    transport = FakeTransport()
    replier = FeishuReplier(lambda: transport)
    msg = InboundMessage(sender="feishu:oc_g", text="x", context_token="om_9", channel="feishu")
    await replier.typing(msg)
    await replier.reply(msg, "完成")
    assert transport.reactions == [("om_9", "OnIt")]
    assert transport.removed == [("om_9", "r-om_9")]
    assert transport.replies == [("om_9", "完成")]
    assert replier.channel == "feishu"


async def test_should_chunk_reply_and_still_clear_reaction_when_send_fails() -> None:
    transport = FakeTransport()

    def boom(message_id: str, text: str) -> None:
        raise RuntimeError("api down")

    transport.reply = boom  # type: ignore[method-assign]
    replier = FeishuReplier(lambda: transport)
    msg = InboundMessage(sender="feishu:oc_g", text="x", context_token="om_9", channel="feishu")
    await replier.typing(msg)
    with pytest.raises(RuntimeError, match="api down"):
        await replier.reply(msg, "x")
    assert transport.removed == [("om_9", "r-om_9")]


async def test_should_fail_clearly_when_replying_without_transport() -> None:
    replier = FeishuReplier(lambda: None)
    msg = InboundMessage(sender="feishu:oc_g", text="x", context_token="om_9", channel="feishu")
    with pytest.raises(RuntimeError, match="飞书"):
        await replier.reply(msg, "x")
    assert asyncio.iscoroutinefunction(replier.typing)


def test_should_pass_registration_mode_to_runner(store: SqliteFeishuStore) -> None:
    runner = FakeRunner(result=OK)
    svc = RegistrationService(runner, store, on_bound=lambda b: None)
    svc.start(tenant_id=None, owner_user_id=None, create_only=False)
    wait_state(svc, RegState.bound)
    assert runner.create_only_seen is False


def test_should_default_to_create_only(store: SqliteFeishuStore) -> None:
    runner = FakeRunner(result=OK)
    svc = RegistrationService(runner, store, on_bound=lambda b: None)
    svc.start(tenant_id=None, owner_user_id=None)
    wait_state(svc, RegState.bound)
    assert runner.create_only_seen is True


def test_should_pass_target_app_id_to_runner(store: SqliteFeishuStore) -> None:
    runner = FakeRunner(result=OK)
    svc = RegistrationService(runner, store, on_bound=lambda b: None)
    svc.start(tenant_id=None, owner_user_id=None, create_only=False, app_id="cli_a1b2c3d4e5f6g7h8")
    wait_state(svc, RegState.bound)
    assert runner.app_id_seen == "cli_a1b2c3d4e5f6g7h8"


# ---------------------------------------------------------------- 语音:转写后当文字处理
class VoiceTransport(FakeTransport):
    def __init__(
        self, transcript: str | Exception = "帮我看下日志", audio: bytes | None = b"OPUSDATA"
    ) -> None:
        super().__init__()
        self.transcript = transcript
        self.audio = audio
        self.transcribed: list[bytes] = []

    def download(self, message_id: str, kind: str, key: str) -> bytes | None:
        self.last_download = (kind, key)
        return self.audio

    def transcribe(self, audio: bytes) -> str:
        self.transcribed.append(audio)
        if isinstance(self.transcript, Exception):
            raise self.transcript
        return self.transcript


def voice_event(chat_type: str = "p2p") -> dict[str, Any]:
    e = ev(
        chat_type=chat_type,
        mentions=chat_type != "p2p",
        msg_type="audio",
        content={"file_key": "file_v3_a", "duration": 2000},
    )
    return e


async def make_voice_rig(tmp_path: Path, transport: VoiceTransport) -> Rig:
    rig = Rig(tmp_path, binding())
    rig.transport = transport  # type: ignore[assignment]
    rig.svc._get_transport = lambda: transport  # type: ignore[attr-defined]
    return rig


async def test_should_transcribe_voice_and_emit_it_as_text_message(tmp_path: Path) -> None:
    t = VoiceTransport("帮我看下日志")
    rig = await make_voice_rig(tmp_path, t)
    assert await rig.svc.handle(voice_event()) == "emitted"
    m = rig.emitted[0]
    assert (m.text, m.is_voice, m.channel) == ("帮我看下日志", True, "feishu")
    assert t.last_download == ("audio", "file_v3_a")
    assert t.transcribed == [b"OPUSDATA"]
    assert any(
        "帮我看下日志" in text for _, text in t.replies
    )  # 把听到的内容回显,听错了用户能立刻发现


async def test_should_ask_user_to_resend_when_transcript_is_empty(tmp_path: Path) -> None:
    t = VoiceTransport("   ")
    rig = await make_voice_rig(tmp_path, t)
    assert await rig.svc.handle(voice_event()) == "voice_empty"
    assert rig.emitted == [] and "没听清" in t.replies[0][1]


async def test_should_degrade_politely_when_transcription_fails(tmp_path: Path) -> None:
    t = VoiceTransport(RuntimeError("code=99991672 no permission"))
    rig = await make_voice_rig(tmp_path, t)
    assert await rig.svc.handle(voice_event()) == "voice_failed"
    assert rig.emitted == []
    reply = t.replies[0][1]
    assert "文字" in reply and "99991672" not in reply  # 对用户说人话,不泄露内部错误码


async def test_should_report_voice_failed_when_audio_cannot_be_downloaded(tmp_path: Path) -> None:
    t = VoiceTransport(audio=None)
    rig = await make_voice_rig(tmp_path, t)
    assert await rig.svc.handle(voice_event()) == "voice_failed"


async def test_should_apply_group_rules_to_voice_too(tmp_path: Path) -> None:
    t = VoiceTransport()
    rig = await make_voice_rig(tmp_path, t)
    unmentioned = voice_event("group")
    unmentioned["message"]["mentions"] = []
    assert await rig.svc.handle(unmentioned) == "ignored"
    assert t.transcribed == []  # 没资格的语音不浪费一次识别调用


# ---------------------------------------------------------------- 缺权限:把开通链接发给用户
PERM_URL = "https://open.feishu.cn/app/cli_a1b2c3d4e5f6g7h8/auth?q=speech_to_text:speech&op_from=openapi&token_type=tenant"


async def test_should_include_grant_url_in_reply_when_voice_recognition_lacks_permission(
    tmp_path: Path,
) -> None:
    t = VoiceTransport(
        RuntimeError(
            f"飞书语音识别失败:code=99991672 msg=Access denied [speech_to_text:speech] {PERM_URL}"
        )
    )
    rig = await make_voice_rig(tmp_path, t)
    assert await rig.svc.handle(voice_event()) == "voice_failed"
    reply = t.replies[0][1]
    assert PERM_URL in reply
    assert "权限" in reply and "99991672" not in reply  # 链接给,错误码仍不外露


async def test_should_not_invent_a_url_for_non_permission_failures(tmp_path: Path) -> None:
    t = VoiceTransport(RuntimeError("code=500 internal"))
    rig = await make_voice_rig(tmp_path, t)
    await rig.svc.handle(voice_event())
    assert "https://" not in t.replies[0][1]


async def test_should_include_grant_url_when_attachment_download_lacks_permission(
    tmp_path: Path,
) -> None:
    class Denied(FakeTransport):
        def download(self, message_id: str, kind: str, key: str) -> bytes | None:
            raise RuntimeError(f"飞书下载资源失败:code=99991672 msg=Access denied {PERM_URL}")

    rig = Rig(tmp_path, binding())
    t = Denied()
    rig.svc._get_transport = lambda: t  # type: ignore[attr-defined]
    out = await rig.svc.handle(
        ev(
            chat_type="p2p",
            mentions=False,
            msg_type="file",
            content={"file_key": "f1", "file_name": "a.pdf"},
        )
    )
    assert out == "attachment_failed"
    assert PERM_URL in t.replies[0][1]


# ---------------------------------------------------------------- 可插拔识别后端
async def test_should_prefer_injected_transcriber_over_the_feishu_one(tmp_path: Path) -> None:
    t = VoiceTransport(RuntimeError("飞书这条路不通"))
    rig = await make_voice_rig(tmp_path, t)
    rig.svc._transcriber = lambda audio: "第三方转写结果"  # type: ignore[attr-defined]
    assert await rig.svc.handle(voice_event()) == "emitted"
    assert rig.emitted[0].text == "第三方转写结果"
    assert t.transcribed == []


async def test_should_explain_quota_style_failures_without_leaking_codes(tmp_path: Path) -> None:
    t = VoiceTransport(
        RuntimeError("飞书语音识别失败:code=99991400 msg=request trigger frequency limit")
    )
    rig = await make_voice_rig(tmp_path, t)
    await rig.svc.handle(voice_event())
    reply = t.replies[0][1]
    assert "99991400" not in reply
    assert "OGW_STT" in reply or "第三方" in reply  # 告诉管理员有替代办法
