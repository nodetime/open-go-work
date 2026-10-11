"""命脉状态(ADR-005):一进一出——微信通道(消息入口)/ OSS(交付出口)。

微信直取 /api/status 的 state(零成本);OSS 探针(oss-share check,秒级)
带 TTL 缓存——概览页 5s 轮询绝不能每次都真探。红灯=断命脉,值得挂顶栏。"""
from __future__ import annotations

import time


class VitalsService:
    """oss_probe 为鸭子类型(async (name) -> {"state","detail"}),组装根注入。"""

    def __init__(self, oss_probe, oss_ttl: int = 300) -> None:
        self._oss_probe = oss_probe
        self._oss_ttl = oss_ttl
        self._oss_cache: dict | None = None
        self._oss_at = 0.0

    def snapshot(self, wechat: str) -> dict:
        """微信态直取(offline/running);OSS 惰性用缓存。同步轻查询。"""
        return {
            "wechat": "ok" if wechat == "running" else "bad",
            "oss": self._oss_cache or {"state": "unknown", "detail": "尚未探测"},
        }

    async def snapshot_async(self, wechat: str) -> dict:
        """同 snapshot,但 OSS 缓存过期时真探一次(入口在概览页轮询/手动刷新)。"""
        if self._oss_cache is None or time.time() - self._oss_at > self._oss_ttl:
            try:
                self._oss_cache = await self._oss_probe("oss_ak")
            except Exception as e:  # 探针崩了也是「受限」,不是命脉断
                self._oss_cache = {"state": "blocked", "detail": f"探测失败:{e}"}
            self._oss_at = time.time()
        return self.snapshot(wechat)
