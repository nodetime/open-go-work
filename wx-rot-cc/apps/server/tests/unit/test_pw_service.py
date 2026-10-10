"""PwService:busy 拒并发 + 后台任务结果落 last。"""
import asyncio

from application.pw_service import PwService
from infrastructure.pw_manager import PwManager


class FakeMgr(PwManager):
    def __init__(self):  # noqa: D107
        super().__init__()
        self.installed: list = []

    async def install_lib(self, version=""):
        self.installed.append(("lib", version))
        return "pip done"

    async def install_browser(self, b, d):
        self.installed.append(("br", b))
        return "br done"


async def _busy_flow():
    svc = PwService(FakeMgr())
    ok, _ = svc.install_lib("1.63.0")
    assert ok
    ok2, msg = svc.install_browser("chromium", False)
    assert not ok2 and "进行中" in msg
    await asyncio.gather(*svc._bg)
    return svc._last["ok"]


def test_busy拒并发():
    assert asyncio.run(_busy_flow())


async def _last_flow():
    svc = PwService(FakeMgr())
    svc.install_lib("1.62.0")
    await asyncio.gather(*svc._bg)
    return svc


def test_后台任务落last():
    svc = asyncio.run(_last_flow())
    assert svc._last["ok"] and "pip done" in svc._last["detail"]
    assert svc._busy is False
