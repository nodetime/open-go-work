"""Playwright 运行时管理用例:状态查询 + 装/卸后台化(照 CCVersionService 骨架)。

装库/装浏览器是分钟级网络动作:后台任务跑,状态可轮询;同一时刻只允许
一个操作(busy 拒并发)。结果带输出尾部(前端看进度卡在哪)。
"""
from __future__ import annotations

import asyncio

from application.ports import PwRuntime


class PwService:
    """mgr 为 Playwright 运行时端口(PwRuntime,组装根注入 infrastructure 实现)——
    架构红线:application 不得 import infrastructure。"""

    def __init__(self, mgr: PwRuntime) -> None:
        self._mgr = mgr
        self._busy = False
        self._last: dict | None = None
        self._bg: list[asyncio.Task] = []

    # ---- 查询 ----
    def status(self) -> dict:
        return {
            "current": self._mgr.current(),
            "lib_versions": self._mgr.lib_versions()[:12],  # 新→旧,截前 12
            "browsers": self._mgr.browser_status(),
            "headless": self._mgr.get_headless(),
            "deps": self._mgr.deps_status(),
            "busy": self._busy,
            "last": self._last,
        }

    # ---- 操作 ----
    def install_lib(self, version: str = "") -> tuple[bool, str]:
        if self._busy:
            return False, "已有 Playwright 操作在进行中"

        async def job() -> None:
            try:
                out = await self._mgr.install_lib(version)
                self._last = {"op": "install_lib", "ok": True, "detail": out[-600:]}
            except Exception as e:
                self._last = {"op": "install_lib", "ok": False, "detail": str(e)}
            finally:
                self._busy = False

        self._busy = True
        self._bg.append(asyncio.create_task(job()))
        return True, "started"

    def install_browser(self, browser: str, with_deps: bool) -> tuple[bool, str]:
        if self._busy:
            return False, "已有 Playwright 操作在进行中"
        if browser != "chromium":  # 本机生态只认 chrome 内核,firefox/webkit 不养
            return False, "浏览器名不认识"

        async def job() -> None:
            try:
                out = await self._mgr.install_browser(browser, with_deps)
                self._last = {"op": "install_browser", "ok": True, "detail": out[-600:]}
            except Exception as e:
                self._last = {"op": "install_browser", "ok": False, "detail": str(e)}
            finally:
                self._busy = False

        self._busy = True
        self._bg.append(asyncio.create_task(job()))
        return True, "started"

    def stale(self) -> list[dict]:
        return self._mgr.stale_revisions()

    def clean_stale(self) -> tuple[int, str]:
        """删全部升级残留(当前引用的绝不动);返回删除数与明细。"""
        removed = []
        for x in self._mgr.stale_revisions():
            if self._mgr.uninstall_browser(x["name"], x["revision"]):
                removed.append(f"{x['name']}-{x['revision']}")
        return len(removed), ", ".join(removed) or "(无残留)"

    def uninstall_browser(self, name: str, revision: str) -> tuple[bool, str]:
        if self._busy:
            return False, "已有 Playwright 操作在进行中"
        ok = self._mgr.uninstall_browser(name, revision)
        self._last = {"op": "uninstall", "ok": ok,
                      "detail": f"{name}-{revision}" + ("" if ok else " 不存在")}
        return ok, "ok" if ok else "miss"

    def set_headless(self, v: bool) -> None:
        self._mgr.set_headless(v)

    def install_deps(self, names: list[str]) -> tuple[bool, str]:
        """补齐 one-take 依赖;names 空=补所有缺的。"""
        if self._busy:
            return False, "已有 Playwright 操作在进行中"
        if not names:
            names = [d["name"] for d in self._mgr.deps_status() if not d["ok"]]
        if not names:
            return True, "全部依赖已就绪"

        async def job() -> None:
            try:
                out = await self._mgr.install_deps(names)
                self._last = {"op": "install_deps", "ok": True, "detail": out}
            except Exception as e:
                self._last = {"op": "install_deps", "ok": False, "detail": str(e)}
            finally:
                self._busy = False

        self._busy = True
        self._bg.append(asyncio.create_task(job()))
        return True, "started"
