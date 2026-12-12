"""飞书 SDK 适配层:扫码注册、出站接口、长连接线程。

SDK 的几个脾气(2026-12-11 实验与读源码确认):
- `ws.Client.start()` 永久阻塞,且用模块级事件循环 -> 必须放独立 daemon 线程,不碰我们的主循环;
- 没有公开的 stop() -> 世代号保护:旧连接的迟到事件一律丢弃,并尽力断开(私有 _disconnect + 停循环);
- 事件回调在 SDK 线程里同步执行 -> 只做转 dict 与跨线程投递,重活回主循环。
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import subprocess
import threading
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import lark_oapi as lark
from lark_oapi.api.im.v1 import (
    CreateFileRequest,
    CreateFileRequestBody,
    CreateImageRequest,
    CreateImageRequestBody,
    CreateMessageReactionRequest,
    CreateMessageReactionRequestBody,
    CreateMessageRequest,
    CreateMessageRequestBody,
    DeleteMessageReactionRequest,
    Emoji,
    GetMessageResourceRequest,
    ReplyMessageRequest,
    ReplyMessageRequestBody,
)
from lark_oapi.api.speech_to_text.v1 import (
    FileConfig,
    FileRecognizeSpeechRequest,
    FileRecognizeSpeechRequestBody,
    Speech,
)
from lark_oapi.scene.registration.errors import (
    AppAccessDeniedError,
    AppExpiredError,
    RegisterAppError,
)

from modules.feishu.domain.binding import FeishuBinding
from modules.feishu.domain.errors import RegistrationDenied, RegistrationExpired, RegistrationFailed
from modules.feishu.domain.registration import RegistrationResult

logger = logging.getLogger(__name__)

BOT_EVENTS = ("im.message.receive_v1",)
# 扫码确认页预置的权限。名称由飞书平台校验:未知名称会被确认页忽略,真机扫码时核对一遍。
BOT_SCOPES = (
    "im:message:send_as_bot",
    "im:message.p2p_msg:readonly",
    "im:message.group_at_msg:readonly",
    "im:message:readonly",
    "im:message.reactions:write_only",
    "im:resource",
    "speech_to_text:speech",
)
APP_NAME_PRESET = "{user} 的数字员工"
APP_DESC_PRESET = "open-go-work 云端工作台接入的机器人"
DOMAIN_BY_BRAND = {"feishu": lark.FEISHU_DOMAIN, "lark": lark.LARK_DOMAIN}
DOWNLOAD_MAX_BYTES = 20 * 1024 * 1024  # 与入站附件上限一致;超限即抛,别整个读进内存
CONNECTED_PROBE_SEC = 1.0
CONNECTED_PROBE_TRIES = 15

# 飞书上传限制:图片 10MB、文件 30MB(超出图片上限的大图退化为文件消息)
IMAGE_MAX_BYTES = 10 * 1024 * 1024
FILE_MAX_BYTES = 30 * 1024 * 1024
IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"})
FILE_TYPE_BY_EXTENSION = {
    ".opus": "opus",
    ".ogg": "opus",
    ".mp4": "mp4",
    ".mov": "mp4",
    ".avi": "mp4",
    ".mkv": "mp4",
    ".webm": "mp4",
    ".pdf": "pdf",
    ".doc": "doc",
    ".docx": "doc",
    ".xls": "xls",
    ".xlsx": "xls",
    ".csv": "xls",
    ".ppt": "ppt",
    ".pptx": "ppt",
}

STATE_STOPPED = "stopped"
STATE_CONNECTING = "connecting"
STATE_CONNECTED = "connected"
STATE_ERROR = "error"


# ---------------------------------------------------------------- 扫码注册
class LarkRegistrationRunner:
    """RegistrationRunner 实现:包装 `lark.register_app`(OAuth 设备授权),映射异常。"""

    def run(
        self,
        on_qr: Callable[[str, int], None],
        cancel: threading.Event,
        create_only: bool = True,
        app_id: str | None = None,
    ) -> RegistrationResult:
        try:
            raw = lark.register_app(
                on_qr_code=lambda info: on_qr(str(info["url"]), int(info["expire_in"])),
                cancel_event=cancel,
                source="open-go-work",
                # None 而非 False:SDK 只认 True 才隐藏「选择已有应用」入口
                create_only=True if create_only else None,
                app_id=app_id,
                app_preset={"name": APP_NAME_PRESET, "desc": APP_DESC_PRESET},
                addons={
                    "scopes": {"tenant": list(BOT_SCOPES)},
                    "events": {"items": {"tenant": list(BOT_EVENTS)}},
                },
            )
        except AppAccessDeniedError as exc:
            raise RegistrationDenied(str(exc)) from exc
        except AppExpiredError as exc:
            raise RegistrationExpired(str(exc)) from exc
        except RegisterAppError as exc:
            raise RegistrationFailed(f"{exc.code}: {exc.description}") from exc
        except Exception as exc:
            raise RegistrationFailed(f"{type(exc).__name__}: {exc}") from exc
        info = raw.get("user_info") or {}
        open_id = str(info.get("open_id") or "")
        if not open_id:
            raise RegistrationFailed("飞书没有返回扫码者 open_id,无法确定机器人所有者")
        return RegistrationResult(
            client_id=str(raw["client_id"]),
            client_secret=str(raw["client_secret"]),
            open_id=open_id,
            brand=str(info.get("tenant_brand") or "feishu"),
        )


# ---------------------------------------------------------------- 出站
FFMPEG_TIMEOUT_SEC = 30
SPEECH_ENGINE = "16k_auto"  # 中英混合,16kHz


def silent_sample_ogg() -> bytes:
    """自检用的 1 秒静音 ogg/opus(ffmpeg 现生成):只为验证识别链路通不通,不关心识别出什么。"""
    try:
        proc = subprocess.run(
            [
                "ffmpeg",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "anullsrc=r=16000:cl=mono",
                "-t",
                "1",
                "-c:a",
                "libopus",
                "-f",
                "ogg",
                "pipe:1",
            ],
            capture_output=True,
            timeout=FFMPEG_TIMEOUT_SEC,
            check=False,
        )
    except FileNotFoundError as exc:
        raise RuntimeError("服务器未安装 ffmpeg,无法生成检测音频") from exc
    if proc.returncode != 0 or not proc.stdout:
        raise RuntimeError(f"ffmpeg 生成检测音频失败:{proc.stderr.decode(errors='replace')[:120]}")
    return proc.stdout


def to_pcm16k(audio: bytes) -> bytes:
    """任意常见音频(opus/ogg/mp3/amr…) -> 16kHz 单声道 16bit 小端 PCM,经 ffmpeg 管道转码。"""
    try:
        proc = subprocess.run(
            [
                "ffmpeg",
                "-loglevel",
                "error",
                "-i",
                "pipe:0",
                "-ar",
                "16000",
                "-ac",
                "1",
                "-f",
                "s16le",
                "pipe:1",
            ],
            input=audio,
            capture_output=True,
            timeout=FFMPEG_TIMEOUT_SEC,
            check=False,
        )
    except FileNotFoundError as exc:
        raise RuntimeError("服务器未安装 ffmpeg,无法转码语音") from exc
    if proc.returncode != 0 or not proc.stdout:
        raise RuntimeError(f"ffmpeg 转码失败:{proc.stderr.decode(errors='replace')[:120]}")
    return proc.stdout


def detect_file_type(file_name: str) -> str:
    """扩展名 -> 飞书 file_type;认不出的一律 stream(通用二进制)。"""
    return FILE_TYPE_BY_EXTENSION.get(Path(file_name).suffix.lower(), "stream")


def _post_md(text: str) -> str:
    return json.dumps({"zh_cn": {"content": [[{"tag": "md", "text": text}]]}}, ensure_ascii=False)


def _check(resp: Any, what: str) -> None:
    if not resp.success():
        raise RuntimeError(f"飞书 {what} 失败:code={resp.code} msg={resp.msg}")


class LarkTransport:
    """FeishuTransport 实现:同步 SDK 调用(调用方负责放线程)。"""

    def __init__(self, client: Any) -> None:
        self._c = client

    @staticmethod
    def build_client(binding: FeishuBinding) -> Any:
        return (
            lark.Client.builder()
            .app_id(binding.app_id)
            .app_secret(binding.app_secret)
            .domain(DOMAIN_BY_BRAND.get(binding.brand, lark.FEISHU_DOMAIN))
            .log_level(lark.LogLevel.WARNING)
            .build()
        )

    def bot_open_id(self) -> str:
        req = (
            lark.BaseRequest.builder()
            .http_method(lark.HttpMethod.GET)
            .uri("/open-apis/bot/v3/info")
            .token_types({lark.AccessTokenType.TENANT})
            .build()
        )
        resp = self._c.request(req)
        if resp.raw is None:
            raise RuntimeError("飞书 bot info 无响应体")
        body = json.loads(resp.raw.content)
        open_id = (body.get("bot") or {}).get("open_id")
        if body.get("code") != 0 or not open_id:
            raise RuntimeError(f"飞书 bot info 失败:code={body.get('code')} msg={body.get('msg')}")
        return str(open_id)

    def _recognize(self, audio: bytes, fmt: str) -> Any:
        req = (
            FileRecognizeSpeechRequest.builder()
            .request_body(
                FileRecognizeSpeechRequestBody.builder()
                .speech(Speech.builder().speech(base64.b64encode(audio).decode("ascii")).build())
                .config(
                    FileConfig.builder()
                    .file_id(uuid.uuid4().hex)
                    .format(fmt)
                    .engine_type(SPEECH_ENGINE)
                    .build()
                )
                .build()
            )
            .build()
        )
        return self._c.speech_to_text.v1.speech.file_recognize(req)

    def transcribe(self, audio: bytes) -> str:
        """语音 -> 文字(飞书语音识别接口)。先直接送 opus(飞书语音消息原格式);
        被拒再用 ffmpeg 转 16k 单声道 pcm 重试。官方文档页无法离线抓取,两种格式均为保守尝试。
        需要应用开通 speech_to_text:speech 权限,且租户非免费版。"""
        resp = self._recognize(audio, "opus")
        if not resp.success():
            first = f"code={resp.code} msg={resp.msg}"
            resp = self._recognize(to_pcm16k(audio), "pcm")
            if not resp.success():
                raise RuntimeError(
                    f"飞书语音识别失败:{first};pcm 重试 code={resp.code} msg={resp.msg}"
                )
        return str(resp.data.recognition_text or "")

    def reply(self, message_id: str, text: str) -> None:
        req = (
            ReplyMessageRequest.builder()
            .message_id(message_id)
            .request_body(
                ReplyMessageRequestBody.builder().msg_type("post").content(_post_md(text)).build()
            )
            .build()
        )
        _check(self._c.im.v1.message.reply(req), "回复消息")

    def _create_message(self, chat_id: str, msg_type: str, content: str) -> None:
        req = (
            CreateMessageRequest.builder()
            .receive_id_type("chat_id")
            .request_body(
                CreateMessageRequestBody.builder()
                .receive_id(chat_id)
                .msg_type(msg_type)
                .content(content)
                .build()
            )
            .build()
        )
        _check(self._c.im.v1.message.create(req), "发送消息")

    def send_text(self, chat_id: str, text: str) -> None:
        """主动发文本(定时任务结果、重启补告等没有可回复的原消息时用)。"""
        self._create_message(chat_id, "post", _post_md(text))

    def send_file(self, chat_id: str, path: Path) -> None:
        """上传并发送本机文件:小图片走图片消息,其余走文件消息(参照官方插件的上传流程)。"""
        size = path.stat().st_size
        if path.suffix.lower() in IMAGE_EXTENSIONS and size <= IMAGE_MAX_BYTES:
            self._send_image(chat_id, path)
            return
        if size > FILE_MAX_BYTES:
            raise RuntimeError(f"文件 {path.name} 超过飞书 30MB 上限,请改走分享链接")
        with path.open("rb") as fh:
            up = self._c.im.v1.file.create(
                CreateFileRequest.builder()
                .request_body(
                    CreateFileRequestBody.builder()
                    .file_type(detect_file_type(path.name))
                    .file_name(path.name)
                    .file(fh)
                    .build()
                )
                .build()
            )
        _check(up, "上传文件")
        self._create_message(chat_id, "file", json.dumps({"file_key": up.data.file_key}))

    def _send_image(self, chat_id: str, path: Path) -> None:
        with path.open("rb") as fh:
            up = self._c.im.v1.image.create(
                CreateImageRequest.builder()
                .request_body(
                    CreateImageRequestBody.builder().image_type("message").image(fh).build()
                )
                .build()
            )
        _check(up, "上传图片")
        self._create_message(chat_id, "image", json.dumps({"image_key": up.data.image_key}))

    def add_reaction(self, message_id: str, emoji: str) -> str | None:
        req = (
            CreateMessageReactionRequest.builder()
            .message_id(message_id)
            .request_body(
                CreateMessageReactionRequestBody.builder()
                .reaction_type(Emoji.builder().emoji_type(emoji).build())
                .build()
            )
            .build()
        )
        resp = self._c.im.v1.message_reaction.create(req)
        if not resp.success():
            logger.info("feishu add_reaction skipped: code=%s msg=%s", resp.code, resp.msg)
            return None
        return str(resp.data.reaction_id)

    def remove_reaction(self, message_id: str, reaction_id: str) -> None:
        req = (
            DeleteMessageReactionRequest.builder()
            .message_id(message_id)
            .reaction_id(reaction_id)
            .build()
        )
        self._c.im.v1.message_reaction.delete(req)

    def download(self, message_id: str, kind: str, key: str) -> bytes:
        req = (
            GetMessageResourceRequest.builder()
            .message_id(message_id)
            .file_key(key)
            .type(
                "image" if kind == "image" else "file"
            )  # 消息资源只有 image/file 两类,语音属于 file
            .build()
        )
        resp = self._c.im.v1.message_resource.get(req)
        if not resp.success():
            logger.warning(
                "feishu download failed: kind=%s code=%s msg=%s", kind, resp.code, resp.msg
            )
            # 抛出而不是返回 None:飞书的 msg 里带缺权限的开通链接,调用方要能拿到原话
            raise RuntimeError(f"飞书下载资源失败:code={resp.code} msg={resp.msg}")
        data = bytes(resp.file.read(DOWNLOAD_MAX_BYTES + 1))
        if len(data) > DOWNLOAD_MAX_BYTES:  # 多读 1 字节即可判超限,不把超大文件整个读进内存
            raise RuntimeError(f"飞书资源超过 {DOWNLOAD_MAX_BYTES // (1024 * 1024)}MB 上限")
        return data


# ---------------------------------------------------------------- 事件转换
def sdk_event_to_dict(event: Any) -> dict[str, Any] | None:
    """SDK 事件对象 -> 普通 dict(领域层只吃 dict)。无载荷返回 None。"""
    payload = getattr(event, "event", None)
    if payload is None:
        return None
    data = json.loads(lark.JSON.marshal(payload))
    if "sender" not in data or "message" not in data:
        return None
    return {"sender": data["sender"], "message": data["message"]}


# ---------------------------------------------------------------- 长连接网关
class FeishuGateway:
    def __init__(
        self,
        *,
        loop: asyncio.AbstractEventLoop,
        handler: Callable[[dict[str, Any]], Awaitable[str]],
    ) -> None:
        self._loop = loop
        self._handler = handler
        self._lock = threading.Lock()
        self._generation = 0
        self._cli: Any = None
        self._transport: LarkTransport | None = None
        self.state = STATE_STOPPED
        self.last_error = ""

    # -- 世代 ---------------------------------------------------------
    def _bump_generation(self) -> int:
        with self._lock:
            self._generation += 1
            return self._generation

    def _current(self, generation: int) -> bool:
        with self._lock:
            return generation == self._generation

    def _set(self, generation: int, state: str, error: str = "") -> None:
        with self._lock:
            if generation == self._generation:
                self.state, self.last_error = state, error

    # -- 事件 ---------------------------------------------------------
    def _dispatch(self, generation: int, event: dict[str, Any]) -> None:
        if not self._current(generation):
            return

        async def _run() -> None:
            await self._handler(event)

        future = asyncio.run_coroutine_threadsafe(_run(), self._loop)
        future.add_done_callback(self._log_failure)

    @staticmethod
    def _log_failure(future: Any) -> None:
        exc = future.exception()
        if exc is not None:
            logger.error("feishu inbound handler failed", exc_info=exc)

    def _on_sdk_event(self, generation: int, event: Any) -> None:
        try:
            data = sdk_event_to_dict(event)
        except Exception:
            logger.warning("feishu event convert failed", exc_info=True)
            return
        if data is not None:
            self._dispatch(generation, data)

    # -- 生命周期 -----------------------------------------------------
    def transport(self) -> LarkTransport | None:
        return self._transport if self.state in (STATE_CONNECTING, STATE_CONNECTED) else None

    def start(self, binding: FeishuBinding) -> LarkTransport:
        """起(或重起)连接。返回出站 transport(同一把凭证);事件走构造时的 handler。"""
        self.stop()
        generation = self._bump_generation()
        self._transport = LarkTransport(LarkTransport.build_client(binding))
        self._set(generation, STATE_CONNECTING)
        thread = threading.Thread(
            target=self._run, args=(generation, binding), name="feishu-ws", daemon=True
        )
        thread.start()
        return self._transport

    def stop(self) -> None:
        """尽力断开当前连接并让线程退出;世代号递增保证迟到事件不再被处理。"""
        cli = self._cli
        self._bump_generation()
        self.state, self.last_error = STATE_STOPPED, ""
        self._transport = None
        self._cli = None
        if cli is None:
            return
        try:
            from lark_oapi.ws import client as ws_client

            cli._auto_reconnect = False
            ws_loop = ws_client.loop
            asyncio.run_coroutine_threadsafe(cli._disconnect(), ws_loop)
            ws_loop.call_soon_threadsafe(ws_loop.stop)
        except Exception:
            logger.warning(
                "feishu ws stop is best-effort and failed; stale generation will discard events",
                exc_info=True,
            )

    def _run(self, generation: int, binding: FeishuBinding) -> None:
        try:
            handler = (
                lark.EventDispatcherHandler.builder("", "")
                .register_p2_im_message_receive_v1(
                    lambda data: self._on_sdk_event(generation, data)
                )
                .build()
            )
            cli = lark.ws.Client(
                binding.app_id,
                binding.app_secret,
                event_handler=handler,
                log_level=lark.LogLevel.WARNING,
                domain=DOMAIN_BY_BRAND.get(binding.brand, lark.FEISHU_DOMAIN),
                auto_reconnect=True,
            )
            if not self._current(generation):
                return
            self._cli = cli
            watcher = threading.Thread(
                target=self._watch_connected,
                args=(generation, cli),
                name="feishu-ws-probe",
                daemon=True,
            )
            watcher.start()
            cli.start()  # 阻塞,直到出错或 stop() 停掉循环
        except RuntimeError as exc:
            if "Event loop stopped" not in str(exc):
                self._set(generation, STATE_ERROR, str(exc)[:200])
        except Exception as exc:
            logger.warning("feishu ws terminated: %s", exc)
            self._set(generation, STATE_ERROR, f"{type(exc).__name__}: {exc}"[:200])

    def _watch_connected(self, generation: int, cli: Any) -> None:
        """SDK 没有「已连上」回调:探测私有 _conn(只读),连上即标 connected。"""
        for _ in range(CONNECTED_PROBE_TRIES):
            if not self._current(generation):
                return
            if getattr(cli, "_conn", None) is not None:
                self._set(generation, STATE_CONNECTED)
                return
            threading.Event().wait(CONNECTED_PROBE_SEC)


def check_credentials(app_id: str, app_secret: str, brand: str) -> str:
    """手动填写凭证时的校验:用它换 tenant token 并读 bot 信息,返回 bot open_id。
    凭证不对、应用没开机器人能力都会在这里抛错,不让坏凭证入库。"""
    domain = DOMAIN_BY_BRAND.get(brand, lark.FEISHU_DOMAIN)
    client = (
        lark.Client.builder()
        .app_id(app_id)
        .app_secret(app_secret)
        .domain(domain)
        .log_level(lark.LogLevel.WARNING)
        .build()
    )
    return LarkTransport(client).bot_open_id()
