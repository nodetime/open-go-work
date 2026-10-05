"""CC 运行时版本管理用例:检测 / 升级(装→验→败则回退) / 指定回退。

纯工程无 AI。npm 动作走后台任务(网络下载可达分钟级),状态可轮询;
同一时刻只允许一个版本操作(busy 拒并发)。失败语义分层:
- npm 装失败 / 装后版本不符 → 自动回退到操作前版本,再验证;
- 回退也失败 → rollback_failed,需人工介入(UI 明示)。
"""
from __future__ import annotations

import asyncio
import logging

from application.ports import CCVersionManager
from domain.timeutil import now_utc, to_display
from domain.validators import valid_version

logger = logging.getLogger(__name__)


class CCVersionService:
    def __init__(self, mgr: CCVersionManager) -> None:
        self._mgr = mgr
        self._busy = False
        self._last: dict | None = None
        self._bg: list[asyncio.Task] = []  # 强引用防 GC

    # ---- 查询 ----
    def status(self) -> dict:
        cur = _safe(self._mgr.current)
        latest = _safe(self._mgr.latest)
        return {"current": cur, "latest": latest, "busy": self._busy, "last": self._last}

    def versions(self) -> list[str]:
        return self._mgr.versions()

    # ---- 操作 ----
    def install(self, version: str | None) -> tuple[bool, str, str]:
        """启动后台安装(None=最新版);返回 (ok, code, msg)。

        code: busy(并发拒)/ bad_version(版本非法)/ started(已启动)。
        """
        if self._busy:
            return False, "busy", "已有版本操作在进行中"
        target = version or _safe(self._mgr.latest)
        if not target or not valid_version(target):
            return False, "bad_version", f"版本号非法或缺 latest: {target!r}"
        self._busy = True
        self._bg.append(asyncio.create_task(self._do(target)))
        return True, "started", target

    async def _do(self, target: str) -> None:
        frm = _safe(self._mgr.current)
        base = {"action": "install", "from": frm, "to": target,
                "at": to_display(now_utc())}
        try:
            await asyncio.to_thread(self._mgr.install, target)
            got = await asyncio.to_thread(self._mgr.current)
            if got != target:
                raise RuntimeError(f"装后版本 {got} ≠ 目标 {target}")
            self._last = {**base, "result": "ok", "error": ""}
            logger.info("cc-version install ok: %s -> %s", frm, target)
        except Exception as e:
            rolled = self._rollback(frm, target)
            self._last = {**base, "result": rolled["result"],
                          "error": str(e)[:300], "rollback": rolled}
            logger.error("cc-version install failed: %s -> %s (%s) rollback=%s",
                         frm, target, e, rolled["result"])
        finally:
            self._busy = False

    def _rollback(self, frm: str, target: str) -> dict:
        """装失败后回退到操作前版本;同步(已在后台任务线程语境外)。"""
        if not frm or frm == target:
            return {"result": "skipped", "to": frm, "error": "无起始版本或本就是目标版"}
        try:
            self._mgr.install(frm)
            back = _safe(self._mgr.current)
            if back == frm:
                return {"result": "ok", "to": frm, "error": ""}
            return {"result": "failed", "to": back, "error": f"回退后版本 {back} ≠ {frm}"}
        except Exception as e:
            return {"result": "failed", "to": frm, "error": str(e)[:200]}


def _safe(fn) -> str:
    try:
        return fn()
    except Exception:
        return ""

