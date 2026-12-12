"""钉钉开放接口传输(全异步 httpx):回复、主动发送、文件上传下载、「思考中」表情。

接口出处:官方生态连接器 dingtalk-openclaw-connector 的 services/messaging.ts、media.ts、
core/message-handler.ts(downloadCode 换链接)、utils-legacy.ts(emotion)。
"""

from __future__ import annotations

import json
import time
from collections import OrderedDict
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from modules.dingtalk.domain.errors import ReplyUnavailable
from modules.dingtalk.domain.reply_context import ReplyContext

API = "https://api.dingtalk.com"
OAPI = "https://oapi.dingtalk.com"
TOKEN_HEADER = "x-acs-dingtalk-access-token"
TIMEOUT_SEC = 20.0
CONTEXT_CAPACITY = 2048
TOKEN_SAFETY_SEC = 120  # 提前这么久视为过期,避免卡着边界用到失效 token
WEBHOOK_SAFETY_MS = 5_000
FILE_MAX_BYTES = 20 * 1024 * 1024  # 钉钉机器人文件消息上限
THINKING = {
    "emotionType": 2,
    "emotionName": "🤔思考中",
    "textEmotion": {
        "emotionId": "2659900",
        "emotionName": "🤔思考中",
        "text": "🤔思考中",
        "backgroundId": "im_bg_1",
    },
}


def _is_dingtalk_webhook(url: str) -> bool:
    parsed = urlparse(url)
    host = parsed.hostname or ""
    return parsed.scheme == "https" and (host == "dingtalk.com" or host.endswith(".dingtalk.com"))


def _title_of(text: str) -> str:
    first = text.strip().split("\n", 1)[0]
    return first.lstrip("#*> -\t")[:20] or "消息"


class HttpDingtalkTransport:
    def __init__(
        self,
        client_id: str,
        client_secret: str,
        *,
        http: httpx.AsyncClient | None = None,
        clock: Callable[[], float] = time.time,
        max_download_bytes: int = FILE_MAX_BYTES,
    ) -> None:
        self._id = client_id
        self._secret = client_secret
        self._http = http or httpx.AsyncClient(timeout=TIMEOUT_SEC)
        self._clock = clock
        self._max_download = max_download_bytes
        self._contexts: OrderedDict[str, ReplyContext] = OrderedDict()
        self._token = ("", 0.0)  # (token, 过期的 clock 时刻)
        # 入站消息带来的真实 robotCode:应用型机器人等于 AppKey,不等的只有它才对;
        # 首条消息前退回 client_id
        self._robot_code = ""

    # ---- 回复上下文 ----------------------------------------------------
    def remember(self, ctx: ReplyContext) -> None:
        if ctx.robot_code:
            self._robot_code = ctx.robot_code
        self._contexts[ctx.message_id] = ctx
        self._contexts.move_to_end(ctx.message_id)
        while len(self._contexts) > CONTEXT_CAPACITY:
            self._contexts.popitem(last=False)

    # ---- 鉴权 ----------------------------------------------------------
    async def _access_token(self) -> str:
        token, expires_at = self._token
        if token and self._clock() < expires_at:
            return token
        resp = await self._http.post(
            f"{API}/v1.0/oauth2/accessToken", json={"appKey": self._id, "appSecret": self._secret}
        )
        data = resp.json()
        token = str(data.get("accessToken") or "")
        if resp.status_code >= 400 or not token:
            raise RuntimeError(
                f"钉钉换取 accessToken 失败:{data.get('message') or resp.status_code}"
            )
        self._token = (token, self._clock() + int(data.get("expireIn") or 7200) - TOKEN_SAFETY_SEC)
        return token

    async def _oapi_token(self) -> str:
        """旧版 oapi 域的 token:只有 media/upload 还在用它。"""
        resp = await self._http.get(
            f"{OAPI}/gettoken", params={"appkey": self._id, "appsecret": self._secret}
        )
        data = resp.json()
        if data.get("errcode") != 0 or not data.get("access_token"):
            raise RuntimeError(f"钉钉换取 oapi token 失败:{data.get('errmsg')}")
        return str(data["access_token"])

    async def _api(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        token = await self._access_token()
        resp = await self._http.post(f"{API}{path}", json=body, headers={TOKEN_HEADER: token})
        try:
            data: dict[str, Any] = resp.json()
        except ValueError:
            data = {}
        if resp.status_code >= 400:
            detail = data.get("message") or data.get("code") or resp.status_code
            raise RuntimeError(f"钉钉接口 {path} 失败:{detail}")
        return data

    # ---- 回复 ----------------------------------------------------------
    async def reply(self, message_id: str, text: str) -> None:
        ctx = self._contexts.get(message_id)
        if ctx is None or not ctx.session_webhook:
            raise ReplyUnavailable("没有这条消息的回复上下文(可能服务重启过)")
        if ctx.session_webhook_expires_ms <= self._clock() * 1000 + WEBHOOK_SAFETY_MS:
            raise ReplyUnavailable("这条消息的 sessionWebhook 已过期")
        if not _is_dingtalk_webhook(ctx.session_webhook):
            # webhook 来自入站事件体;若不校验,伪造事件能让控制面向任意地址发请求
            raise ReplyUnavailable("sessionWebhook 不是钉钉域名,已拒绝")
        body = {"msgtype": "markdown", "markdown": {"title": _title_of(text), "text": text}}
        try:
            resp = await self._http.post(ctx.session_webhook, json=body)
            data = resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise ReplyUnavailable(f"sessionWebhook 请求失败:{type(exc).__name__}") from exc
        if data.get("errcode") != 0:
            raise ReplyUnavailable(
                f"sessionWebhook 被拒:{data.get('errmsg') or data.get('errcode')}"
            )

    # ---- 主动发送 ------------------------------------------------------
    @staticmethod
    def _split_target(target: str) -> tuple[str, str]:
        kind, _, ident = target.partition(":")
        if kind not in ("u", "g") or not ident:
            raise ValueError(f"无法识别的发送目标:{target}")
        return kind, ident

    async def _send(self, target: str, msg_key: str, msg_param: dict[str, Any]) -> None:
        kind, ident = self._split_target(target)
        body: dict[str, Any] = {
            "robotCode": self._robot_code or self._id,
            "msgKey": msg_key,
            "msgParam": json.dumps(msg_param, ensure_ascii=False),
        }
        if kind == "g":
            path = "/v1.0/robot/groupMessages/send"
            body["openConversationId"] = ident
        else:
            path = "/v1.0/robot/oToMessages/batchSend"
            body["userIds"] = [ident]
        data = await self._api(path, body)
        invalid = data.get("invalidStaffIdList") or []
        if invalid:
            raise RuntimeError(f"钉钉拒绝了这些接收人(staffId 无效或不在应用可见范围):{invalid}")

    async def send_text(self, target: str, text: str) -> None:
        await self._send(target, "sampleMarkdown", {"title": _title_of(text), "text": text})

    async def send_file(self, target: str, path: Path) -> None:
        if path.stat().st_size > FILE_MAX_BYTES:
            raise RuntimeError(f"文件 {path.name} 超过钉钉 20MB 上限,请改走分享链接")
        oapi_token = await self._oapi_token()
        with path.open("rb") as fh:
            resp = await self._http.post(
                f"{OAPI}/media/upload",
                params={"access_token": oapi_token, "type": "file"},
                files={"media": (path.name, fh, "application/octet-stream")},
            )
        data = resp.json()
        if data.get("errcode") != 0 or not data.get("media_id"):
            raise RuntimeError(f"钉钉上传文件失败:{data.get('errmsg') or resp.status_code}")
        await self._send(
            target,
            "sampleFile",
            {
                "mediaId": data["media_id"],
                "fileName": path.name,
                "fileType": path.suffix.lstrip(".").lower() or "file",
            },
        )

    # ---- 下载 ----------------------------------------------------------
    async def download(self, download_code: str) -> bytes:
        data = await self._api(
            "/v1.0/robot/messageFiles/download",
            {"downloadCode": download_code, "robotCode": self._robot_code or self._id},
        )
        url = str(data.get("downloadUrl") or "")
        if not url:
            raise RuntimeError("钉钉没有返回 downloadUrl(downloadCode 失效或应用缺少下载权限)")
        buffer = bytearray()
        async with self._http.stream("GET", url) as resp:
            if resp.status_code >= 400:
                raise RuntimeError(f"钉钉文件下载失败:HTTP {resp.status_code}")
            async for chunk in resp.aiter_bytes():
                buffer.extend(chunk)
                if len(buffer) > self._max_download:  # 边读边判,别把超大文件整个读进内存
                    raise RuntimeError(f"文件超过 {self._max_download // (1024 * 1024)}MB 上限")
        return bytes(buffer)

    # ---- 思考中表情 ----------------------------------------------------
    def _emotion_body(self, message_id: str) -> dict[str, Any] | None:
        ctx = self._contexts.get(message_id)
        if ctx is None:
            return None
        return {
            "robotCode": ctx.robot_code or self._id,
            "openMsgId": message_id,
            "openConversationId": ctx.conversation_id,
        }

    async def add_thinking(self, message_id: str) -> bool:
        body = self._emotion_body(message_id)
        if body is None:
            return False
        try:
            await self._api("/v1.0/robot/emotion/reply", {**body, **THINKING})
        except Exception:  # 表情是锦上添花,失败不影响回复
            return False
        return True

    async def remove_thinking(self, message_id: str) -> None:
        body = self._emotion_body(message_id)
        if body is None:
            return
        try:
            await self._api("/v1.0/robot/emotion/recall", {**body, **THINKING})
        except Exception:
            return
