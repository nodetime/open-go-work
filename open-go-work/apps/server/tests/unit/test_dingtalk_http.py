"""钉钉基础设施:扫码 HTTP 客户端与开放接口传输。以 MockTransport 校验每个请求的形状。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from modules.dingtalk.domain.errors import ReplyUnavailable
from modules.dingtalk.domain.reply_context import ReplyContext
from modules.dingtalk.infrastructure.registration_client import HttpRegistrationClient
from modules.dingtalk.infrastructure.transport import HttpDingtalkTransport


def mock_client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


# ---------------------------------------------------------------- 扫码客户端
async def test_should_run_init_then_begin_and_return_ticket() -> None:
    seen: list[tuple[str, dict[str, Any]]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        seen.append((req.url.path, body))
        if req.url.path.endswith("/init"):
            return httpx.Response(200, json={"errcode": 0, "nonce": "nr_1", "expires_in": 300})
        return httpx.Response(
            200,
            json={
                "errcode": 0,
                "device_code": "dev1",
                "expires_in": 7200,
                "interval": 2,
                "verification_uri_complete": "https://open-dev.dingtalk.com/openapp/registration/openClaw?user_code=AB-CD",
            },
        )

    client = HttpRegistrationClient(http=mock_client(handler), source="open-go-work")
    ticket = await client.begin()
    assert seen == [
        ("/app/registration/init", {"source": "open-go-work"}),
        ("/app/registration/begin", {"nonce": "nr_1"}),
    ]
    assert (ticket.device_code, ticket.expires_in, ticket.interval) == ("dev1", 7200, 2)
    assert ticket.verification_uri_complete.endswith("user_code=AB-CD")


async def test_should_raise_with_server_message_on_nonzero_errcode() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"errcode": 40001, "errmsg": "bad source"})

    with pytest.raises(RuntimeError, match="bad source"):
        await HttpRegistrationClient(http=mock_client(handler)).begin()


@pytest.mark.parametrize(
    ("payload", "status", "cid", "secret"),
    [
        ({"errcode": 0, "status": "WAITING"}, "WAITING", "", ""),
        (
            {"errcode": 0, "status": "success", "client_id": "dingx", "client_secret": "sec"},
            "SUCCESS",
            "dingx",
            "sec",
        ),
        ({"errcode": 0, "status": "FAIL", "fail_reason": "rejected"}, "FAIL", "", ""),
        ({"errcode": 0, "status": "WEIRD"}, "UNKNOWN", "", ""),
    ],
)
async def test_should_map_poll_results(payload: dict, status: str, cid: str, secret: str) -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        assert json.loads(req.content) == {"device_code": "dev1"}
        return httpx.Response(200, json=payload)

    r = await HttpRegistrationClient(http=mock_client(handler)).poll("dev1")
    assert (r.status, r.client_id, r.client_secret) == (status, cid, secret)


# ---------------------------------------------------------------- 开放接口传输
class Recorder:
    def __init__(self) -> None:
        self.calls: list[httpx.Request] = []
        self.routes: dict[str, Any] = {}

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.calls.append(req)
        key = f"{req.method} {req.url.host}{req.url.path}"
        route = self.routes.get(key)
        if route is None:
            return httpx.Response(404, json={"error": f"no route {key}"})
        return route(req) if callable(route) else httpx.Response(200, json=route)

    def find(self, suffix: str) -> httpx.Request:
        return next(r for r in self.calls if r.url.path.endswith(suffix))


def build(rec: Recorder, now: float = 1_000.0):
    rec.routes["POST api.dingtalk.com/v1.0/oauth2/accessToken"] = {
        "accessToken": "TOK",
        "expireIn": 7200,
    }
    rec.routes["GET oapi.dingtalk.com/gettoken"] = {"errcode": 0, "access_token": "OTOK"}
    clock = {"t": now}
    t = HttpDingtalkTransport("dingbot", "secret", http=mock_client(rec), clock=lambda: clock["t"])
    return t, clock


def ctx(mid: str = "m1", expires_ms: int = 4_102_444_800_000) -> ReplyContext:
    return ReplyContext(
        mid,
        "cidG",
        "dingbot",
        "https://oapi.dingtalk.com/robot/sendBySession?session=s",
        expires_ms,
    )


async def test_should_reply_through_session_webhook_as_markdown() -> None:
    rec = Recorder()
    rec.routes["POST oapi.dingtalk.com/robot/sendBySession"] = {"errcode": 0, "errmsg": "ok"}
    t, _ = build(rec)
    t.remember(ctx())
    await t.reply("m1", "# 标题\n正文")
    req = rec.find("sendBySession")
    body = json.loads(req.content)
    assert body["msgtype"] == "markdown" and body["markdown"]["text"] == "# 标题\n正文"
    assert body["markdown"]["title"] == "标题"
    assert "access-token" not in " ".join(req.headers.keys()).lower()  # webhook 自带授权,不带 token


async def test_should_signal_reply_unavailable_when_context_missing_expired_or_rejected() -> None:
    rec = Recorder()
    rec.routes["POST oapi.dingtalk.com/robot/sendBySession"] = {
        "errcode": 310000,
        "errmsg": "session expired",
    }
    t, _ = build(rec, now=1_000.0)
    with pytest.raises(ReplyUnavailable):  # 没记过
        await t.reply("ghost", "x")
    t.remember(ctx("old", expires_ms=500_000))  # 过期时间早于 now(1000s = 1_000_000ms)
    with pytest.raises(ReplyUnavailable):
        await t.reply("old", "x")
    t.remember(ctx("live"))
    with pytest.raises(ReplyUnavailable, match="session expired"):  # 服务端拒绝
        await t.reply("live", "x")


async def test_should_bound_the_reply_context_cache() -> None:
    rec = Recorder()
    t, _ = build(rec)
    for i in range(2100):
        t.remember(ctx(f"m{i}"))
    with pytest.raises(ReplyUnavailable):
        await t.reply("m0", "x")  # 最早的被挤出,不会无限涨


async def test_should_send_markdown_to_group_and_user_via_open_api() -> None:
    rec = Recorder()
    rec.routes["POST api.dingtalk.com/v1.0/robot/groupMessages/send"] = {"processQueryKey": "pk"}
    rec.routes["POST api.dingtalk.com/v1.0/robot/oToMessages/batchSend"] = {
        "processQueryKey": "pk2"
    }
    t, _ = build(rec)
    await t.send_text("g:cidG", "群通知")
    await t.send_text("u:staff1", "私信")
    g = rec.find("groupMessages/send")
    gb = json.loads(g.content)
    assert (gb["robotCode"], gb["openConversationId"], gb["msgKey"]) == (
        "dingbot",
        "cidG",
        "sampleMarkdown",
    )
    assert json.loads(gb["msgParam"])["text"] == "群通知"
    assert g.headers["x-acs-dingtalk-access-token"] == "TOK"
    ub = json.loads(rec.find("oToMessages/batchSend").content)
    assert ub["userIds"] == ["staff1"] and "openConversationId" not in ub


async def test_should_reject_unknown_target_kind_and_report_api_errors() -> None:
    rec = Recorder()
    rec.routes["POST api.dingtalk.com/v1.0/robot/oToMessages/batchSend"] = lambda r: httpx.Response(
        400, json={"code": "invalidParameter", "message": "bad staff"}
    )
    t, _ = build(rec)
    with pytest.raises(ValueError):
        await t.send_text("x:abc", "t")
    with pytest.raises(RuntimeError, match="bad staff"):
        await t.send_text("u:staff1", "t")


async def test_should_report_invalid_staff_ids_returned_with_http_200() -> None:
    rec = Recorder()
    rec.routes["POST api.dingtalk.com/v1.0/robot/oToMessages/batchSend"] = {
        "processQueryKey": "pk",
        "invalidStaffIdList": ["staff1"],
        "flowControlledStaffIdList": [],
    }
    t, _ = build(rec)
    with pytest.raises(RuntimeError, match="staff1"):
        await t.send_text("u:staff1", "t")


async def test_should_cache_the_access_token_until_it_nears_expiry() -> None:
    rec = Recorder()
    rec.routes["POST api.dingtalk.com/v1.0/robot/groupMessages/send"] = {"processQueryKey": "pk"}
    t, clock = build(rec)
    await t.send_text("g:c", "1")
    await t.send_text("g:c", "2")
    tokens = [c for c in rec.calls if c.url.path.endswith("oauth2/accessToken")]
    assert len(tokens) == 1
    clock["t"] += 7200  # 过期后重新换
    await t.send_text("g:c", "3")
    assert len([c for c in rec.calls if c.url.path.endswith("oauth2/accessToken")]) == 2


async def test_should_download_by_exchanging_the_code_for_a_url() -> None:
    rec = Recorder()
    rec.routes["POST api.dingtalk.com/v1.0/robot/messageFiles/download"] = {
        "downloadUrl": "https://dl.example.com/f/1"
    }
    rec.routes["GET dl.example.com/f/1"] = lambda r: httpx.Response(200, content=b"FILEBYTES")
    t, _ = build(rec)
    assert await t.download("code1") == b"FILEBYTES"
    body = json.loads(rec.find("messageFiles/download").content)
    assert body == {"downloadCode": "code1", "robotCode": "dingbot"}


async def test_should_fail_download_when_no_url_is_returned() -> None:
    rec = Recorder()
    rec.routes["POST api.dingtalk.com/v1.0/robot/messageFiles/download"] = {}
    t, _ = build(rec)
    with pytest.raises(RuntimeError, match="downloadUrl"):
        await t.download("code1")


async def test_should_upload_media_then_send_file_message(tmp_path: Path) -> None:
    rec = Recorder()
    rec.routes["POST oapi.dingtalk.com/media/upload"] = {"errcode": 0, "media_id": "@lADxxx"}
    rec.routes["POST api.dingtalk.com/v1.0/robot/groupMessages/send"] = {"processQueryKey": "pk"}
    t, _ = build(rec)
    f = tmp_path / "报告.pdf"
    f.write_bytes(b"%PDF-1.4 x")
    await t.send_file("g:cidG", f)
    up = rec.find("media/upload")
    assert up.url.params["access_token"] == "OTOK" and up.url.params["type"] == "file"
    assert b"%PDF-1.4" in up.content
    sent = json.loads(rec.find("groupMessages/send").content)
    assert sent["msgKey"] == "sampleFile"
    assert json.loads(sent["msgParam"]) == {
        "mediaId": "@lADxxx",
        "fileName": "报告.pdf",
        "fileType": "pdf",
    }


async def test_should_refuse_oversize_files_and_report_upload_failures(tmp_path: Path) -> None:
    rec = Recorder()
    rec.routes["POST oapi.dingtalk.com/media/upload"] = {
        "errcode": 40004,
        "errmsg": "invalid media",
    }
    t, _ = build(rec)
    ok = tmp_path / "a.txt"
    ok.write_text("x")
    with pytest.raises(RuntimeError, match="invalid media"):
        await t.send_file("u:s1", ok)
    huge = tmp_path / "huge.bin"
    with huge.open("wb") as fh:
        fh.truncate(20 * 1024 * 1024 + 1)
    with pytest.raises(RuntimeError, match="20"):
        await t.send_file("u:s1", huge)


async def test_should_attach_and_recall_thinking_emotion_with_conversation_context() -> None:
    rec = Recorder()
    rec.routes["POST api.dingtalk.com/v1.0/robot/emotion/reply"] = {"success": True}
    rec.routes["POST api.dingtalk.com/v1.0/robot/emotion/recall"] = {"success": True}
    t, _ = build(rec)
    t.remember(ctx("m1"))
    assert await t.add_thinking("m1") is True
    body = json.loads(rec.find("emotion/reply").content)
    assert (body["openMsgId"], body["openConversationId"], body["robotCode"]) == (
        "m1",
        "cidG",
        "dingbot",
    )
    await t.remove_thinking("m1")
    assert json.loads(rec.find("emotion/recall").content)["openMsgId"] == "m1"


async def test_should_swallow_emotion_failures() -> None:
    rec = Recorder()  # 没配 emotion 路由 -> 404
    t, _ = build(rec)
    t.remember(ctx("m1"))
    assert await t.add_thinking("m1") is False
    assert await t.add_thinking("unknown") is False
    await t.remove_thinking("m1")  # 不抛


async def test_should_prefer_the_robot_code_seen_on_inbound_messages_for_proactive_calls(
    tmp_path: Path,
) -> None:
    rec = Recorder()
    rec.routes["POST api.dingtalk.com/v1.0/robot/groupMessages/send"] = {"processQueryKey": "pk"}
    rec.routes["POST api.dingtalk.com/v1.0/robot/messageFiles/download"] = {
        "downloadUrl": "https://dl.example.com/f/1"
    }
    rec.routes["GET dl.example.com/f/1"] = lambda r: httpx.Response(200, content=b"X")
    rec.routes["POST oapi.dingtalk.com/media/upload"] = {"errcode": 0, "media_id": "@m"}
    t, _ = build(rec)
    await t.send_text("g:c", "before any message")  # 还没见过入站消息:退回 client_id
    assert json.loads(rec.find("groupMessages/send").content)["robotCode"] == "dingbot"
    t.remember(
        ReplyContext(
            "m1",
            "cidG",
            "realrobotcode",
            "https://oapi.dingtalk.com/robot/sendBySession?session=s",
            4_102_444_800_000,
        )
    )
    rec.calls.clear()
    await t.send_text("g:c", "after")
    await t.download("code1")
    f = tmp_path / "a.txt"
    f.write_text("x")
    await t.send_file("g:c", f)
    sends = [json.loads(c.content) for c in rec.calls if c.url.path.endswith("groupMessages/send")]
    assert [s["robotCode"] for s in sends] == ["realrobotcode", "realrobotcode"]
    assert json.loads(rec.find("messageFiles/download").content)["robotCode"] == "realrobotcode"


async def test_should_ignore_empty_robot_code_when_remembering() -> None:
    rec = Recorder()
    rec.routes["POST api.dingtalk.com/v1.0/robot/groupMessages/send"] = {"processQueryKey": "pk"}
    t, _ = build(rec)
    t.remember(ReplyContext("m1", "cidG", "", "", 0))
    await t.send_text("g:c", "x")
    assert json.loads(rec.find("groupMessages/send").content)["robotCode"] == "dingbot"


@pytest.mark.parametrize(
    "webhook",
    ["https://evil.example.com/robot/sendBySession", "http://oapi.dingtalk.com/robot/x",
     "https://dingtalk.com.evil.io/robot/x", "not a url"],
)
async def test_should_refuse_session_webhooks_outside_dingtalk(webhook: str) -> None:
    rec = Recorder()
    t, _ = build(rec)
    t.remember(ReplyContext("m1", "cidG", "dingbot", webhook, 4_102_444_800_000))
    with pytest.raises(ReplyUnavailable):  # 伪造事件里的 webhook 不能把平台变成对外代理
        await t.reply("m1", "x")
    assert rec.calls == []
