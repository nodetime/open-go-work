"""飞书基础设施层:注册包装的异常映射、出站接口的参数形状、SDK 事件转 dict、网关世代保护。
真实网络不在单测范围:SDK 以假对象注入。"""

from __future__ import annotations

import io
import json
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import lark_oapi as lark
import pytest
from lark_oapi.api.im.v1 import P2ImMessageReceiveV1
from lark_oapi.scene.registration.errors import (
    AppAccessDeniedError,
    AppExpiredError,
    RegisterAppError,
)

from modules.feishu.domain.errors import RegistrationDenied, RegistrationExpired, RegistrationFailed
from modules.feishu.infrastructure.gateway import (
    BOT_EVENTS,
    BOT_SCOPES,
    FeishuGateway,
    LarkRegistrationRunner,
    LarkTransport,
    sdk_event_to_dict,
)


# ---------------------------------------------------------------- 注册包装
def test_should_map_sdk_result_and_pass_addons_and_create_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, Any] = {}

    def fake_register(**kw: Any) -> dict[str, Any]:
        seen.update(kw)
        kw["on_qr_code"]({"url": "https://q", "expire_in": 600})
        return {
            "client_id": "cli_x",
            "client_secret": "sec",
            "user_info": {"open_id": "ou_o", "tenant_brand": "lark"},
        }

    monkeypatch.setattr(lark, "register_app", fake_register)
    qrs: list[tuple[str, int]] = []
    result = LarkRegistrationRunner().run(lambda u, e: qrs.append((u, e)), threading.Event())
    assert qrs == [("https://q", 600)]
    assert (result.client_id, result.client_secret, result.open_id, result.brand) == (
        "cli_x",
        "sec",
        "ou_o",
        "lark",
    )
    assert seen["create_only"] is True
    assert seen["addons"]["events"]["items"]["tenant"] == list(BOT_EVENTS)
    assert seen["addons"]["scopes"]["tenant"] == list(BOT_SCOPES)
    assert "im.message.receive_v1" in BOT_EVENTS


@pytest.mark.parametrize(
    ("raised", "expected"),
    [
        (AppAccessDeniedError("access_denied", "no"), RegistrationDenied),
        (AppExpiredError("expired_token", "late"), RegistrationExpired),
        (RegisterAppError("abort", "cancelled"), RegistrationFailed),
        (OSError("net"), RegistrationFailed),
    ],
)
def test_should_map_sdk_errors(
    monkeypatch: pytest.MonkeyPatch, raised: Exception, expected: type
) -> None:
    def boom(**kw: Any) -> None:
        raise raised

    monkeypatch.setattr(lark, "register_app", boom)
    with pytest.raises(expected):
        LarkRegistrationRunner().run(lambda u, e: None, threading.Event())


def test_should_fail_when_sdk_returns_no_owner_open_id(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lark, "register_app", lambda **kw: {"client_id": "c", "client_secret": "s"})
    with pytest.raises(RegistrationFailed, match="open_id"):
        LarkRegistrationRunner().run(lambda u, e: None, threading.Event())


# ---------------------------------------------------------------- 出站
class _Resp:
    def __init__(self, ok: bool = True, code: int = 0, msg: str = "", **attrs: Any) -> None:
        self._ok, self.code, self.msg = ok, code, msg
        self.__dict__.update(attrs)

    def success(self) -> bool:
        return self._ok


class _Msg:
    def __init__(self) -> None:
        self.reply_req: Any = None
        self.reply_resp = _Resp()

    def reply(self, req: Any) -> _Resp:
        self.reply_req = req
        return self.reply_resp


class _React:
    def __init__(self) -> None:
        self.created: Any = None
        self.deleted: Any = None
        self.create_resp = _Resp(data=SimpleNamespace(reaction_id="rid_1"))

    def create(self, req: Any) -> _Resp:
        self.created = req
        return self.create_resp

    def delete(self, req: Any) -> _Resp:
        self.deleted = req
        return _Resp()


class _Res:
    def __init__(self) -> None:
        self.req: Any = None
        self.resp = _Resp(file=io.BytesIO(b"BYTES"))

    def get(self, req: Any) -> _Resp:
        self.req = req
        return self.resp


def fake_client(bot_open_id: str = "ou_bot") -> tuple[Any, _Msg, _React, _Res]:
    msg, react, res = _Msg(), _React(), _Res()
    raw = SimpleNamespace(content=json.dumps({"code": 0, "bot": {"open_id": bot_open_id}}).encode())
    client = SimpleNamespace(
        im=SimpleNamespace(
            v1=SimpleNamespace(message=msg, message_reaction=react, message_resource=res)
        ),
        request=lambda req: SimpleNamespace(code=0, raw=raw, success=lambda: True),
    )
    return client, msg, react, res


def test_should_reply_with_post_markdown_body() -> None:
    client, msg, _, _ = fake_client()
    LarkTransport(client).reply("om_1", "**你好**")
    req = msg.reply_req
    assert req.message_id == "om_1"
    assert req.request_body.msg_type == "post"
    body = json.loads(req.request_body.content)
    assert body == {"zh_cn": {"content": [[{"tag": "md", "text": "**你好**"}]]}}


def test_should_raise_with_api_code_when_reply_fails() -> None:
    client, msg, _, _ = fake_client()
    msg.reply_resp = _Resp(ok=False, code=230002, msg="bot not in chat")
    with pytest.raises(RuntimeError, match="230002"):
        LarkTransport(client).reply("om_1", "x")


def test_should_return_reaction_id_and_swallow_failures() -> None:
    client, _, react, _ = fake_client()
    t = LarkTransport(client)
    assert t.add_reaction("om_1", "OnIt") == "rid_1"
    assert react.created.request_body.reaction_type.emoji_type == "OnIt"
    react.create_resp = _Resp(ok=False, code=1, msg="x")
    assert t.add_reaction("om_1", "OnIt") is None  # 表情失败不是业务失败


def test_should_remove_reaction_and_download_resource_bytes() -> None:
    client, _, react, res = fake_client()
    t = LarkTransport(client)
    t.remove_reaction("om_1", "rid_1")
    assert (react.deleted.message_id, react.deleted.reaction_id) == ("om_1", "rid_1")
    assert t.download("om_1", "image", "img_k") == b"BYTES"
    assert (res.req.message_id, res.req.file_key, res.req.type) == ("om_1", "img_k", "image")
    res.resp = _Resp(ok=False, code=9, msg="gone")
    with pytest.raises(RuntimeError, match="code=9"):  # 抛出带飞书原话:缺权限的开通链接就在 msg 里
        t.download("om_1", "file", "f")


def test_should_refuse_resources_over_the_download_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    from modules.feishu.infrastructure import gateway

    monkeypatch.setattr(gateway, "DOWNLOAD_MAX_BYTES", 3)
    client, *_ = fake_client()
    with pytest.raises(RuntimeError, match="上限"):
        LarkTransport(client).download("om_1", "file", "f")


def test_should_read_bot_open_id_from_bot_info() -> None:
    client, *_ = fake_client("ou_me")
    assert LarkTransport(client).bot_open_id() == "ou_me"


# ---------------------------------------------------------------- SDK 事件 -> dict
def test_should_convert_sdk_event_to_plain_dict() -> None:
    # SDK 模型从嵌套 dict 构造(真实事件即 JSON 反序列化而来)
    event = P2ImMessageReceiveV1(
        {
            "event": {
                "sender": {"sender_id": {"open_id": "ou_u"}, "sender_type": "user"},
                "message": {
                    "message_id": "om_1",
                    "chat_id": "oc_1",
                    "chat_type": "group",
                    "message_type": "text",
                    "content": json.dumps({"text": "@_user_1 hi"}),
                    "mentions": [{"key": "@_user_1", "id": {"open_id": "ou_bot"}, "name": "bot"}],
                },
            }
        }
    )
    d = sdk_event_to_dict(event)
    assert d is not None
    assert d["sender"]["sender_id"]["open_id"] == "ou_u"
    assert d["message"]["message_id"] == "om_1"
    assert d["message"]["mentions"][0]["id"]["open_id"] == "ou_bot"


def test_should_return_none_for_event_without_payload() -> None:
    assert sdk_event_to_dict(P2ImMessageReceiveV1({})) is None


# ---------------------------------------------------------------- 网关世代保护
async def test_should_drop_events_from_a_stale_generation() -> None:
    delivered: list[dict[str, Any]] = []

    async def handler(ev: dict[str, Any]) -> str:
        delivered.append(ev)
        return "emitted"

    import asyncio

    gw = FeishuGateway(loop=asyncio.get_running_loop(), handler=handler)
    gen1 = gw._bump_generation()
    gen2 = gw._bump_generation()
    gw._dispatch(gen1, {"n": 1})  # 旧连接的迟到事件
    gw._dispatch(gen2, {"n": 2})
    await asyncio.sleep(0.05)
    assert delivered == [{"n": 2}]


# ------------------------------------------------ 主动发送与文件上传(参照官方 media.ts)
class _Upload:
    """im.v1.file / im.v1.image 的 create:记录入参,按脚本返回 key。"""

    def __init__(self, key_attr: str, key: str) -> None:
        self.req: Any = None
        self.resp = _Resp(data=SimpleNamespace(**{key_attr: key}))

    def create(self, req: Any) -> _Resp:
        self.req = req
        return self.resp


class _Create:
    def __init__(self) -> None:
        self.req: Any = None
        self.resp = _Resp()

    def create(self, req: Any) -> _Resp:
        self.req = req
        return self.resp


def media_client() -> tuple[Any, _Upload, _Upload, _Create]:
    files, images, messages = (
        _Upload("file_key", "file_v3_k"),
        _Upload("image_key", "img_v3_k"),
        _Create(),
    )
    client = SimpleNamespace(
        im=SimpleNamespace(v1=SimpleNamespace(file=files, image=images, message=messages)),
    )
    return client, files, images, messages


def test_should_send_markdown_text_to_chat_proactively() -> None:
    client, _, _, messages = media_client()
    LarkTransport(client).send_text("oc_1", "定时任务完成")
    req = messages.req
    assert (req.receive_id_type, req.request_body.receive_id, req.request_body.msg_type) == (
        "chat_id",
        "oc_1",
        "post",
    )
    assert json.loads(req.request_body.content) == {
        "zh_cn": {"content": [[{"tag": "md", "text": "定时任务完成"}]]}
    }


def test_should_upload_and_send_a_pdf_as_file_message(tmp_path: Path) -> None:
    client, files, _, messages = media_client()
    f = tmp_path / "报告.pdf"
    f.write_bytes(b"%PDF-1.4 x")
    LarkTransport(client).send_file("oc_1", f)
    up = files.req.request_body
    assert (up.file_type, up.file_name) == ("pdf", "报告.pdf")
    msg = messages.req.request_body
    assert (msg.msg_type, json.loads(msg.content)) == ("file", {"file_key": "file_v3_k"})


def test_should_send_small_png_as_image_message_and_big_one_as_file(tmp_path: Path) -> None:
    client, files, images, messages = media_client()
    t = LarkTransport(client)
    small = tmp_path / "a.png"
    small.write_bytes(b"\x89PNG" + b"x" * 100)
    t.send_file("oc_1", small)
    assert images.req.request_body.image_type == "message"
    assert (messages.req.request_body.msg_type, json.loads(messages.req.request_body.content)) == (
        "image",
        {"image_key": "img_v3_k"},
    )
    big = tmp_path / "b.png"
    big.write_bytes(b"x" * (10 * 1024 * 1024 + 1))  # 超过图片接口 10MB 上限:退化成文件消息
    t.send_file("oc_1", big)
    assert messages.req.request_body.msg_type == "file"
    assert files.req.request_body.file_type == "stream"


def test_should_refuse_files_over_the_30mb_file_limit(tmp_path: Path) -> None:
    client, *_ = media_client()
    huge = tmp_path / "x.zip"
    with huge.open("wb") as fh:
        fh.truncate(30 * 1024 * 1024 + 1)
    with pytest.raises(RuntimeError, match="30"):
        LarkTransport(client).send_file("oc_1", huge)


def test_should_raise_when_upload_does_not_return_a_key(tmp_path: Path) -> None:
    client, files, _, _ = media_client()
    files.resp = _Resp(ok=False, code=234006, msg="too big")
    f = tmp_path / "a.txt"
    f.write_text("x")
    with pytest.raises(RuntimeError, match="234006"):
        LarkTransport(client).send_file("oc_1", f)


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("a.pdf", "pdf"),
        ("a.DOCX", "doc"),
        ("a.xlsx", "xls"),
        ("a.csv", "xls"),
        ("a.pptx", "ppt"),
        ("a.mp4", "mp4"),
        ("a.opus", "opus"),
        ("a.zip", "stream"),
        ("noext", "stream"),
    ],
)
def test_should_map_extensions_to_feishu_file_types(name: str, expected: str) -> None:
    from modules.feishu.infrastructure.gateway import detect_file_type

    assert detect_file_type(name) == expected


def test_should_not_pass_create_only_when_selecting_an_existing_bot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, Any] = {}

    def fake_register(**kw: Any) -> dict[str, Any]:
        seen.update(kw)
        return {"client_id": "c", "client_secret": "s", "user_info": {"open_id": "ou_o"}}

    monkeypatch.setattr(lark, "register_app", fake_register)
    LarkRegistrationRunner().run(lambda u, e: None, threading.Event(), create_only=False)
    assert seen["create_only"] is None  # 落地页同时展示「创建新应用」与「选择已有应用」
    assert seen["addons"]["events"]["items"]["tenant"] == list(
        BOT_EVENTS
    )  # 选已有也补齐收发所需配置


def test_should_hand_app_id_to_sdk_so_the_flow_updates_that_app(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, Any] = {}

    def fake_register(**kw: Any) -> dict[str, Any]:
        seen.update(kw)
        return {"client_id": "c", "client_secret": "s", "user_info": {"open_id": "ou_o"}}

    monkeypatch.setattr(lark, "register_app", fake_register)
    LarkRegistrationRunner().run(
        lambda u, e: None, threading.Event(), create_only=False, app_id="cli_a1b2c3d4e5f6g7h8"
    )
    assert seen["app_id"] == "cli_a1b2c3d4e5f6g7h8"
    assert seen["create_only"] is None


# ---------------------------------------------------------------- 语音识别
class _Speech:
    def __init__(self) -> None:
        self.reqs: list[Any] = []
        self.script: list[Any] = []

    def file_recognize(self, req: Any) -> Any:
        self.reqs.append(req)
        return self.script.pop(0)


def speech_client(script: list[Any]) -> tuple[Any, _Speech]:
    sp = _Speech()
    sp.script = script
    return SimpleNamespace(speech_to_text=SimpleNamespace(v1=SimpleNamespace(speech=sp))), sp


def test_should_map_audio_download_to_file_resource_type() -> None:
    client, _, _, res = fake_client()
    LarkTransport(client).download("om_1", "audio", "file_k")
    assert res.req.type == "file"  # 飞书消息资源只有 image / file 两种类型,语音属于 file


def test_should_transcribe_opus_directly_when_feishu_accepts_it() -> None:
    client, sp = speech_client([_Resp(data=SimpleNamespace(recognition_text="你好世界"))])
    assert LarkTransport(client).transcribe(b"OPUS") == "你好世界"
    body = sp.reqs[0].request_body
    assert body.config.format == "opus" and body.config.engine_type == "16k_auto"
    import base64

    assert base64.b64decode(body.speech.speech) == b"OPUS"
    assert body.config.file_id  # 必填的请求唯一 id


def test_should_retry_as_pcm_when_opus_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    import modules.feishu.infrastructure.gateway as gw

    monkeypatch.setattr(gw, "to_pcm16k", lambda data: b"PCM16K")
    client, sp = speech_client(
        [
            _Resp(ok=False, code=1, msg="bad format"),
            _Resp(data=SimpleNamespace(recognition_text="第二次成功")),
        ]
    )
    assert LarkTransport(client).transcribe(b"OPUS") == "第二次成功"
    assert [r.request_body.config.format for r in sp.reqs] == ["opus", "pcm"]
    import base64

    assert base64.b64decode(sp.reqs[1].request_body.speech.speech) == b"PCM16K"


def test_should_raise_with_api_error_when_both_attempts_fail(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import modules.feishu.infrastructure.gateway as gw

    monkeypatch.setattr(gw, "to_pcm16k", lambda data: b"PCM")
    client, _ = speech_client(
        [_Resp(ok=False, code=7, msg="no perm"), _Resp(ok=False, code=7, msg="no perm")]
    )
    with pytest.raises(RuntimeError, match="7"):
        LarkTransport(client).transcribe(b"OPUS")


def test_should_convert_audio_to_16k_mono_pcm_with_ffmpeg(tmp_path: Path) -> None:
    import shutil
    import subprocess

    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg 不在 PATH")
    from modules.feishu.infrastructure.gateway import to_pcm16k

    src = tmp_path / "t.ogg"
    subprocess.run(
        [
            "ffmpeg",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=1",
            "-c:a",
            "libopus",
            str(src),
        ],
        check=True,
    )
    pcm = to_pcm16k(src.read_bytes())
    assert 30000 <= len(pcm) <= 34000  # 1 秒 * 16000 采样 * 2 字节
