"""扫码接入状态机:后台线程跑阻塞的 register_app,前端轮询 status。

状态:idle -> waiting(拿到二维码) -> bound | expired | denied | error;cancel 回 idle。
一次只允许一个进行中的注册:重复 start 返回当前快照(二维码不变,前端刷新页面也能续上)。
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

from modules.feishu.application.ports import FeishuStore, RegistrationRunner
from modules.feishu.domain.binding import FeishuBinding
from modules.feishu.domain.errors import RegistrationDenied, RegistrationExpired, RegistrationFailed

logger = logging.getLogger(__name__)


class RegState(StrEnum):
    idle = "idle"
    waiting = "waiting"
    bound = "bound"
    expired = "expired"
    denied = "denied"
    error = "error"


@dataclass(frozen=True, slots=True)
class RegSnapshot:
    state: RegState
    qr_url: str | None = None
    expires_in: int | None = None
    started_at: float | None = None
    error: str = ""


class RegistrationService:
    def __init__(
        self,
        runner: RegistrationRunner,
        store: FeishuStore,
        on_bound: Callable[[FeishuBinding], None],
    ) -> None:
        self._runner = runner
        self._store = store
        self._on_bound = on_bound
        self._lock = threading.Lock()
        self._snap = RegSnapshot(RegState.idle)
        self._cancel = threading.Event()
        self._thread: threading.Thread | None = None

    def status(self) -> RegSnapshot:
        with self._lock:
            return self._snap

    def start(
        self,
        *,
        tenant_id: int | None,
        owner_user_id: int | None,
        create_only: bool = True,
        app_id: str | None = None,
    ) -> RegSnapshot:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return self._snap
            self._cancel = threading.Event()
            self._snap = RegSnapshot(RegState.waiting, started_at=time.time())
            cancel = self._cancel
            self._thread = threading.Thread(
                target=self._run,
                args=(tenant_id, owner_user_id, cancel, create_only, app_id),
                name="feishu-register",
                daemon=True,
            )
            self._thread.start()
            return self._snap

    def cancel(self) -> RegSnapshot:
        with self._lock:
            self._cancel.set()
            thread = self._thread
        if thread is not None:
            thread.join(timeout=3)
        with self._lock:
            if self._snap.state is RegState.waiting:
                self._snap = RegSnapshot(RegState.idle)
            return self._snap

    def _set(self, snap: RegSnapshot, cancel: threading.Event) -> None:
        with self._lock:
            if self._cancel is cancel and not cancel.is_set():
                self._snap = snap

    def _on_qr(self, url: str, expire_in: int, cancel: threading.Event) -> None:
        with self._lock:
            if self._cancel is cancel and not cancel.is_set():
                self._snap = RegSnapshot(
                    RegState.waiting,
                    qr_url=url,
                    expires_in=expire_in,
                    started_at=self._snap.started_at,
                )

    def _run(
        self,
        tenant_id: int | None,
        owner_user_id: int | None,
        cancel: threading.Event,
        create_only: bool,
        app_id: str | None,
    ) -> None:
        try:
            result = self._runner.run(
                lambda url, exp: self._on_qr(url, exp, cancel), cancel, create_only, app_id
            )
        except RegistrationDenied:
            self._set(RegSnapshot(RegState.denied, error="你在飞书里拒绝了授权"), cancel)
            return
        except RegistrationExpired:
            self._set(RegSnapshot(RegState.expired, error="二维码已过期,请重新生成"), cancel)
            return
        except RegistrationFailed as exc:
            self._set(RegSnapshot(RegState.error, error=str(exc)[:200]), cancel)
            return
        except Exception as exc:  # 兜底:线程里的未知异常不能悄悄消失
            logger.exception("feishu registration crashed")
            self._set(RegSnapshot(RegState.error, error=f"内部错误:{type(exc).__name__}"), cancel)
            return
        if cancel.is_set():
            return
        binding = self._store.save(
            app_id=result.client_id,
            app_secret=result.client_secret,
            brand=result.brand,
            owner_open_id=result.open_id,
            tenant_id=tenant_id,
            owner_user_id=owner_user_id,
        )
        logger.info("feishu bound: app_id=%s brand=%s", binding.app_id, binding.brand)
        self._set(RegSnapshot(RegState.bound), cancel)
        try:
            self._on_bound(binding)
        except Exception:
            logger.exception("feishu on_bound hook failed")
