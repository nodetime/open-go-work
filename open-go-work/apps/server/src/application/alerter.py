"""失败告警出口:站点/定时任务失败时通知机主。

优先发给绑定的微信机主(首个联系人);微信没接或没起时,退到最近接入的飞书/钉钉会话,
这样只用 IM 的用户也能收到告警,而不是静默丢失。告警本身失败只记日志,绝不影响调用方。
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

logger = logging.getLogger(__name__)


class ImAlerter:
    def __init__(self, bridge: Any, contacts: Any, projects: Any, sender_router: Any) -> None:
        self._bridge = bridge
        self._contacts = contacts
        self._projects = projects
        self._router = sender_router

    def _wechat_owner(self) -> str | None:
        if self._bridge.bot is None:
            return None
        all_contacts = self._contacts.list_all()
        if not all_contacts:
            return None
        first = all_contacts[0]
        return getattr(first, "sender", None) or getattr(first, "wxid", None)

    async def alert(self, text: str) -> None:
        wechat = self._wechat_owner()
        try:
            if wechat:
                await asyncio.to_thread(self._bridge.send_text, wechat, text)
                return
            im_sender = self._projects.latest_im_sender()
            if im_sender:
                await asyncio.to_thread(self._router.send_text, im_sender, text)
        except Exception:
            logger.warning("alert delivery failed", exc_info=True)
