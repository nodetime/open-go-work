"""扫码接入状态机:主事件循环里的后台任务轮询 poll,前端轮询 status。

状态:idle -> waiting(拿到二维码) -> bound | expired | failed | error;cancel 回 idle。
一次只允许一个进行中的注册:重复 start 返回当前快照(二维码不变,刷新页面也能续上)。
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import StrEnum

from modules.dingtalk.application.ports import DingtalkStore, RegistrationClient
from modules.dingtalk.domain.binding import DingtalkBinding

logger = logging.getLogger(__name__)

TRANSIENT_RETRY_WINDOW_SEC = 120.0  # 网络抖动/未知状态的容忍窗口,与官方生态连接器一致
MIN_POLL_INTERVAL_SEC = 1.0


class RegState(StrEnum):
    idle = "idle"
    waiting = "waiting"
    bound = "bound"
    expired = "expired"
    failed = "failed"
    error = "error"


@dataclass(frozen=True, slots=True)
class RegSnapshot:
    state: RegState
    qr_url: str | None = None
    expires_in: int | None = None
    error: str = ""


class RegistrationService:
    def __init__(
        self,
        client: RegistrationClient,
        store: DingtalkStore,
        on_bound: Callable[[DingtalkBinding], Awaitable[None]],
        *,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._client = client
        self._store = store
        self._on_bound = on_bound
        self._sleep = sleep
        self._clock = clock
        self._snap = RegSnapshot(RegState.idle)
        self._task: asyncio.Task[None] | None = None
        self._start_lock = asyncio.Lock()  # begin() 要 await,并发两次发起别各开一个轮询任务

    def status(self) -> RegSnapshot:
        return self._snap

    async def start(self, *, tenant_id: int | None, owner_user_id: int | None) -> RegSnapshot:
        async with self._start_lock:
            return await self._start_locked(tenant_id, owner_user_id)

    async def _start_locked(self, tenant_id: int | None, owner_user_id: int | None) -> RegSnapshot:
        if self._task is not None and not self._task.done():
            return self._snap
        try:
            ticket = await self._client.begin()
        except Exception as exc:
            logger.warning("dingtalk registration begin failed", exc_info=True)
            self._snap = RegSnapshot(RegState.error, error=f"发起接入失败:{str(exc)[:160]}")
            return self._snap
        self._snap = RegSnapshot(
            RegState.waiting, qr_url=ticket.verification_uri_complete, expires_in=ticket.expires_in
        )
        self._task = asyncio.create_task(self._poll(ticket, tenant_id, owner_user_id))
        return self._snap

    async def cancel(self) -> RegSnapshot:
        task = self._task
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        if self._snap.state is RegState.waiting:
            self._snap = RegSnapshot(RegState.idle)
        return self._snap

    async def _poll(self, ticket, tenant_id: int | None, owner_user_id: int | None) -> None:
        deadline = self._clock() + max(ticket.expires_in, 1)
        interval = max(float(ticket.interval), 0.0) or MIN_POLL_INTERVAL_SEC
        transient_since: float | None = None
        while self._clock() < deadline:
            await self._sleep(interval)
            try:
                result = await self._client.poll(ticket.device_code)
            except Exception:
                transient_since = self._tolerate(transient_since)
                if transient_since is None:
                    self._snap = RegSnapshot(RegState.error, error="轮询授权结果持续失败,请重试")
                    return
                continue
            if result.status == "WAITING":
                transient_since = None
                continue
            if result.status == "SUCCESS":
                await self._bind(result.client_id, result.client_secret, tenant_id, owner_user_id)
                return
            if result.status == "EXPIRED":
                self._snap = RegSnapshot(RegState.expired, error="二维码已过期,请重新生成")
                return
            if result.status == "FAIL":
                reason = result.fail_reason or "授权被拒绝或失败"
                self._snap = RegSnapshot(RegState.failed, error=reason[:200])
                return
            transient_since = self._tolerate(transient_since)  # UNKNOWN:当作暂时异常
            if transient_since is None:
                self._snap = RegSnapshot(RegState.error, error="授权返回了无法识别的状态,请重试")
                return
        self._snap = RegSnapshot(RegState.expired, error="二维码已过期,请重新生成")

    def _tolerate(self, since: float | None) -> float | None:
        """首次异常开窗;窗内继续容忍返回窗起点,超窗返回 None 表示放弃。"""
        now = self._clock()
        since = since if since is not None else now
        return since if now - since < TRANSIENT_RETRY_WINDOW_SEC else None

    async def _bind(
        self, client_id: str, client_secret: str, tenant_id: int | None, owner_user_id: int | None
    ) -> None:
        if not client_id or not client_secret:
            self._snap = RegSnapshot(RegState.error, error="授权成功但没有返回凭证")
            return
        try:
            binding = self._store.save(
                client_id=client_id,
                client_secret=client_secret,
                tenant_id=tenant_id,
                owner_user_id=owner_user_id,
            )
        except Exception:
            # 不吞:否则 poll 任务带异常结束,状态永远停在 waiting,前端一直轮询
            logger.exception("dingtalk binding save failed: client_id=%s", client_id)
            self._snap = RegSnapshot(RegState.error, error="授权成功但保存凭证失败,请重试")
            return
        logger.info("dingtalk bound: client_id=%s", binding.client_id)
        self._snap = RegSnapshot(RegState.bound)
        try:
            await self._on_bound(binding)
        except Exception:
            logger.exception("dingtalk on_bound hook failed")
