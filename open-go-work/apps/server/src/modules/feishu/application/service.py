"""飞书域门面:路由层与组装根只和它打交道。

职责:扫码绑定 -> 拉起长连接 -> 记 bot open_id;解绑;策略更新;状态汇总。
绑定回调发生在注册线程,经 run_coroutine_threadsafe 回主循环做连接(SDK 同步调用放线程)。
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from modules.feishu.application.ports import FeishuStore, RegistrationRunner
from modules.feishu.application.registration_service import RegistrationService, RegSnapshot
from modules.feishu.domain.binding import FeishuBinding
from modules.feishu.domain.policy import GroupScope
from modules.feishu.domain.speech import classify_stt_failure, user_hint

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class VoiceCheck:
    state: str  # ok | quota | permission | other
    detail: str  # 脱敏截断后的原因(给管理员看,不含密钥)
    hint: str
    permission_url: str = ""


def _short(text: str, limit: int = 160) -> str:
    return text.replace("\n", " ")[:limit]


@dataclass(frozen=True, slots=True)
class FeishuStatus:
    binding: FeishuBinding | None
    connection_state: str
    connection_error: str


class FeishuService:
    def __init__(
        self,
        *,
        store: FeishuStore,
        runner: RegistrationRunner,
        gateway: Any,
        loop: asyncio.AbstractEventLoop,
        credential_checker: Callable[[str, str, str], str],
        transcriber: Callable[[bytes], str] | None = None,
        sample_audio: Callable[[], bytes] | None = None,
    ) -> None:
        self._check_credentials = credential_checker
        self._transcriber = transcriber
        self._sample_audio = sample_audio or (lambda: b"")
        self._store = store
        self._gateway = gateway
        self._loop = loop
        self._registration = RegistrationService(runner, store, on_bound=self._on_bound)

    # -- 查询 ---------------------------------------------------------
    def get_binding(self) -> FeishuBinding | None:
        return self._store.get()

    def transport(self) -> Any:
        return self._gateway.transport()

    def status(self) -> FeishuStatus:
        return FeishuStatus(self._store.get(), self._gateway.state, self._gateway.last_error)

    # -- 扫码 ---------------------------------------------------------
    def register_start(
        self,
        tenant_id: int | None,
        owner_user_id: int | None,
        create_only: bool = True,
        app_id: str | None = None,
    ) -> RegSnapshot:
        return self._registration.start(
            tenant_id=tenant_id,
            owner_user_id=owner_user_id,
            create_only=create_only,
            app_id=app_id,
        )

    def register_status(self) -> RegSnapshot:
        return self._registration.status()

    def register_cancel(self) -> RegSnapshot:
        return self._registration.cancel()

    def bind_manual(
        self,
        *,
        app_id: str,
        app_secret: str,
        brand: str,
        owner_open_id: str,
        tenant_id: int | None,
        owner_user_id: int | None,
    ) -> FeishuBinding:
        """已有机器人:用户直接给 App ID/Secret。先校验再入库,坏凭证抛 RuntimeError 不落库。
        owner_open_id 可空:此时「仅授权成员」模式下只有白名单成员有权限。"""
        try:
            self._check_credentials(app_id, app_secret, brand)
        except Exception as exc:
            raise RuntimeError(f"凭证校验失败:{exc}") from exc
        binding = self._store.save(
            app_id=app_id,
            app_secret=app_secret,
            brand=brand,
            owner_open_id=owner_open_id,
            tenant_id=tenant_id,
            owner_user_id=owner_user_id,
        )
        self._on_bound(binding)
        return binding

    def _on_bound(self, binding: FeishuBinding) -> None:
        asyncio.run_coroutine_threadsafe(self.connect(binding), self._loop)

    # -- 连接 ---------------------------------------------------------
    async def connect(self, binding: FeishuBinding) -> None:
        try:
            transport = await asyncio.to_thread(self._gateway.start, binding)
            bot_open_id = await asyncio.to_thread(transport.bot_open_id)
            self._store.set_bot_open_id(bot_open_id)
        except Exception:
            logger.warning("feishu connect failed: app_id=%s", binding.app_id, exc_info=True)

    async def start_if_bound(self) -> None:
        binding = self._store.get()
        if binding is not None:
            await self.connect(binding)

    async def shutdown(self) -> None:
        await asyncio.to_thread(self._gateway.stop)

    # -- 语音识别自检 ---------------------------------------------------
    async def check_voice(self) -> VoiceCheck:
        """拿一段静音走一遍当前识别链路(第三方优先、飞书兜底),回答「能不能用、为什么不能、怎么办」。
        识别出空串也算通:这里只验证链路,不验证准确率。"""
        if self._transcriber is None:
            return VoiceCheck("other", "未装配语音识别", "")
        try:
            audio = await asyncio.to_thread(self._sample_audio)
            await asyncio.to_thread(self._transcriber, audio)
        except Exception as exc:
            failure = classify_stt_failure(str(exc))
            return VoiceCheck(
                failure.kind, _short(str(exc)), user_hint(failure), failure.permission_url
            )
        return VoiceCheck("ok", "", "")

    # -- 变更 ---------------------------------------------------------
    def update_policy(self, scope: GroupScope, allowlist: list[str]) -> FeishuBinding | None:
        return self._store.update_policy(scope, allowlist)

    def unbind(self) -> bool:
        self._gateway.stop()
        return self._store.delete()
