"""钉钉 Stream 长连接网关:官方 SDK 纯 asyncio,直接跑在主事件循环的任务里,有正式 stop()。

关键约束:Stream 回调必须尽快 ack,否则钉钉会因超时重投。所以回调里只把业务丢进后台任务就返回 200。
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections.abc import Awaitable, Callable
from typing import Any

import dingtalk_stream
from dingtalk_stream import AckMessage, CallbackHandler, CallbackMessage

from modules.dingtalk.domain.binding import DingtalkBinding
from modules.dingtalk.infrastructure.transport import HttpDingtalkTransport

logger = logging.getLogger(__name__)

STATE_STOPPED = "stopped"
STATE_CONNECTING = "connecting"
STATE_CONNECTED = "connected"
STATE_ERROR = "error"
STOP_TIMEOUT_SEC = 5.0


def default_stream_factory(client_id: str, client_secret: str) -> Any:
    return dingtalk_stream.DingTalkStreamClient(
        dingtalk_stream.Credential(client_id, client_secret)
    )


class _BotHandler(CallbackHandler):
    """机器人消息回调:立即 ack,业务异步。迟到的(已停止/已换代)回调只 ack 不处理。"""

    def __init__(self, gateway: DingtalkGateway, generation: int) -> None:
        super().__init__()
        self._gateway = gateway
        self._generation = generation

    async def process(self, message: CallbackMessage) -> tuple[int, str]:
        self._gateway._dispatch(self._generation, message.data)
        return AckMessage.STATUS_OK, "OK"


class DingtalkGateway:
    def __init__(
        self,
        *,
        handler: Callable[[dict[str, Any]], Awaitable[str]],
        stream_factory: Callable[[str, str], Any] = default_stream_factory,
    ) -> None:
        self._handler = handler
        self._stream_factory = stream_factory
        self._generation = 0
        self._client: Any = None
        self._task: asyncio.Task[None] | None = None
        self._transport: HttpDingtalkTransport | None = None
        self._jobs: set[asyncio.Task[None]] = set()
        self._failure = ""
        self._stopped = True

    # ---- 状态 ----------------------------------------------------------
    @property
    def state(self) -> str:
        if self._stopped:
            return STATE_STOPPED
        if self._failure:
            return STATE_ERROR
        return (
            STATE_CONNECTED
            if getattr(self._client, "websocket", None) is not None
            else STATE_CONNECTING
        )

    @property
    def last_error(self) -> str:
        return self._failure

    def transport(self) -> HttpDingtalkTransport | None:
        """连不上(错误/已停止)时不对外提供出站能力:调用方得到明确的「钉钉未连接」而不是静默失败。"""
        return self._transport if self.state in (STATE_CONNECTING, STATE_CONNECTED) else None

    # ---- 分发 ----------------------------------------------------------
    def _dispatch(self, generation: int, raw: Any) -> None:
        if generation != self._generation or self._stopped:
            return
        try:
            data = json.loads(raw) if isinstance(raw, str) else raw
        except ValueError:
            logger.warning("dingtalk callback payload is not json")
            return
        if not isinstance(data, dict):
            return
        job = asyncio.create_task(self._run_handler(data))
        self._jobs.add(job)
        job.add_done_callback(self._jobs.discard)

    async def _run_handler(self, data: dict[str, Any]) -> None:
        try:
            await self._handler(data)
        except Exception:
            logger.error("dingtalk inbound handler failed", exc_info=True)

    # ---- 生命周期 ------------------------------------------------------
    async def start(self, binding: DingtalkBinding) -> HttpDingtalkTransport:
        """起(或重起)连接;先彻底停掉旧的。返回出站传输(同一把凭证)。"""
        await self.stop()
        self._generation += 1
        generation = self._generation
        self._stopped = False
        self._failure = ""
        self._transport = HttpDingtalkTransport(binding.client_id, binding.client_secret)
        client = self._stream_factory(binding.client_id, binding.client_secret)
        client.register_callback_handler(
            dingtalk_stream.ChatbotMessage.TOPIC, _BotHandler(self, generation)
        )
        self._client = client
        self._task = asyncio.create_task(self._run(generation, client))
        return self._transport

    async def _run(self, generation: int, client: Any) -> None:
        try:
            await client.start()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("dingtalk stream terminated: %s", exc, exc_info=True)
            if generation == self._generation:
                self._failure = f"{type(exc).__name__}: {exc}"[:200]

    async def stop(self) -> None:
        self._stopped = True
        self._generation += 1  # 作废在途回调
        client, task = self._client, self._task
        self._client = self._task = None
        self._transport = None
        self._failure = ""
        if client is not None:
            with contextlib.suppress(Exception):
                await client.stop()
        if task is not None:
            try:
                await asyncio.wait_for(task, timeout=STOP_TIMEOUT_SEC)
            except (TimeoutError, asyncio.CancelledError):
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task
            except Exception:
                logger.debug("dingtalk stream task ended with error during stop", exc_info=True)


async def check_credentials(client_id: str, client_secret: str) -> None:
    """手动填凭证时的校验:用它换一次 accessToken。凭证不对在这里抛错,不让坏凭证入库。"""
    await HttpDingtalkTransport(client_id, client_secret)._access_token()
