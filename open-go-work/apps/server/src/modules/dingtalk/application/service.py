"""钉钉域门面:路由层与组装根只和它打交道。

职责:扫码绑定 -> 拉起 Stream 长连接;手动填凭证绑定;解绑;策略更新;状态汇总。全异步。
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from modules.dingtalk.application.ports import DingtalkStore, RegistrationClient
from modules.dingtalk.application.registration_service import RegistrationService, RegSnapshot
from modules.dingtalk.domain.binding import DingtalkBinding
from modules.dingtalk.domain.policy import GroupScope

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class DingtalkStatus:
    binding: DingtalkBinding | None
    connection_state: str
    connection_error: str


class DingtalkService:
    def __init__(
        self,
        *,
        store: DingtalkStore,
        registration_client: RegistrationClient,
        gateway: Any,
        credential_checker: Callable[[str, str], Awaitable[None]],
        poll_sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._store = store
        self._gateway = gateway
        self._check_credentials = credential_checker
        self._registration = RegistrationService(
            registration_client, store, on_bound=self.connect, sleep=poll_sleep
        )

    # -- 查询 ---------------------------------------------------------
    def get_binding(self) -> DingtalkBinding | None:
        return self._store.get()

    def transport(self) -> Any:
        return self._gateway.transport()

    def status(self) -> DingtalkStatus:
        return DingtalkStatus(self._store.get(), self._gateway.state, self._gateway.last_error)

    # -- 扫码 ---------------------------------------------------------
    async def register_start(self, tenant_id: int | None, owner_user_id: int | None) -> RegSnapshot:
        return await self._registration.start(tenant_id=tenant_id, owner_user_id=owner_user_id)

    def register_status(self) -> RegSnapshot:
        return self._registration.status()

    async def register_cancel(self) -> RegSnapshot:
        return await self._registration.cancel()

    # -- 连接 ---------------------------------------------------------
    async def connect(self, binding: DingtalkBinding) -> None:
        try:
            await self._gateway.start(binding)
        except Exception:
            logger.warning(
                "dingtalk connect failed: client_id=%s", binding.client_id, exc_info=True
            )

    async def start_if_bound(self) -> None:
        binding = self._store.get()
        if binding is not None:
            await self.connect(binding)

    async def shutdown(self) -> None:
        await self._gateway.stop()

    # -- 变更 ---------------------------------------------------------
    async def bind_manual(
        self,
        *,
        client_id: str,
        client_secret: str,
        tenant_id: int | None,
        owner_user_id: int | None,
    ) -> DingtalkBinding:
        """已有应用:用户直接给 Client ID/Secret。
        先真连一次钉钉校验再入库,坏凭证抛 RuntimeError 不落库。"""
        try:
            await self._check_credentials(client_id, client_secret)
        except Exception as exc:
            raise RuntimeError(f"凭证校验失败:{exc}") from exc
        binding = self._store.save(
            client_id=client_id,
            client_secret=client_secret,
            tenant_id=tenant_id,
            owner_user_id=owner_user_id,
        )
        await self.connect(binding)
        return binding

    def update_policy(self, scope: GroupScope, allowlist: list[str]) -> DingtalkBinding | None:
        return self._store.update_policy(scope, allowlist)

    async def unbind(self) -> bool:
        await self._gateway.stop()
        return self._store.delete()
