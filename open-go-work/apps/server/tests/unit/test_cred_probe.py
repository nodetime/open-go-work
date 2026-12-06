"""凭证测活 · OSS:走 OssAdmin 统一通道(同一脚本、同一配置源),结果三态映射。"""
from __future__ import annotations

import pytest

from infrastructure import cred_probe


class _FakeAdmin:
    def __init__(self, *, configured: bool, result: str = "", error: str = "") -> None:
        self._configured, self._result, self._error = configured, result, error

    def configured(self) -> bool:
        return self._configured

    async def run_cli(self, *args: str, timeout: float = 60.0) -> str:
        if self._error:
            raise RuntimeError(self._error)
        return self._result


@pytest.mark.parametrize(("admin", "state"), [
    (_FakeAdmin(configured=False), "unset"),
    (_FakeAdmin(configured=True, result="[oss-share] check OK\n"), "ok"),
    (_FakeAdmin(configured=True, error="AccessDenied: The bucket you access"), "invalid"),
    (_FakeAdmin(configured=True, error="oss-share check 超时(25s)"), "blocked"),
])
async def test_should_map_oss_check_to_state_when_probing(monkeypatch, admin, state):
    monkeypatch.setattr(cred_probe, "OssAdmin", lambda: admin)
    assert (await cred_probe._oss())["state"] == state
