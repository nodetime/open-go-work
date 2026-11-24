"""OSS 管理四件套用例:密钥文件纪律 / 掩码 / 统一 CLI 注入 / 并发拒 / 失败留痕。

账本 G4:此前零测试——密钥处理是 SaaS 化配置入口的凭据泄露面,回归防线必须有。
"""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from infrastructure.oss_admin import USER_SITE, OssAdmin, _parse_env


class _FakeProc:
    """异步子进程替身:communicate 回固定输出。"""

    def __init__(self, out: bytes = b"", rc: int = 0) -> None:
        self._out = out
        self.returncode = rc

    async def communicate(self):
        return self._out, b""


def test_save写env_出生即600_缺项与非法值拒(tmp_path: Path):
    adm = OssAdmin(managed_env=tmp_path / "env")
    adm.save("AKID123456", "SKSECRET987654", "bucket-x", "https://oss.example.com")
    p = tmp_path / "env"
    assert p.stat().st_mode & 0o777 == 0o600  # 出生即 600,无 0644 竞窗
    cfg = _parse_env(p)
    assert cfg["OSS_ACCESS_KEY_ID"] == "AKID123456"
    assert cfg["OSS_ENDPOINT"] == "https://oss.example.com"

    with pytest.raises(ValueError, match="必填"):
        adm.save("", "s", "b", "e")
    with pytest.raises(ValueError, match="非法字符"):  # 换行可伪造额外 env 行
        adm.save("AK\nOSS_EVIL=1", "s", "b", "e")
    with pytest.raises(ValueError, match="非法字符"):
        adm.save("AK", "s k", "b", "e")  # 空格同样拒


def test_status_密钥只掩码回显(tmp_path: Path):
    adm = OssAdmin(managed_env=tmp_path / "env")
    adm.save("AKID1234567890", "SKSECRET987654", "bucket-x", "https://e.example.com")
    st = adm.status()
    assert "SKSECRET" not in str(st)  # SK 只进不回
    assert "***" in st["config"]["key_id"]  # AK 掩码
    assert st["config"]["configured"] is True


def test_run_cli统一注入_OSS_SHARE_ENV与PYTHONPATH前置(tmp_path: Path, monkeypatch):
    """B1 核心:管理文件存在时显式指路;PYTHONPATH 前置合并不覆盖继承值。"""
    adm = OssAdmin(managed_env=tmp_path / "env")
    adm.save("AK", "SK", "b", "e")
    # 被测是 env 注入,CLI 定位不吃环境
    monkeypatch.setattr(adm, "resolve_cli", lambda: "/fake/oss-share")
    captured: dict = {}

    async def fake_exec(*args: str, **kw: object) -> _FakeProc:
        captured["argv"], captured["env"] = list(args), kw.get("env")
        return _FakeProc(b"[oss-share] check OK\n")

    monkeypatch.setattr(
        "infrastructure.oss_admin.asyncio.create_subprocess_exec", fake_exec)
    monkeypatch.setenv("PYTHONPATH", "/inherited")

    out = asyncio.run(adm.run_cli("check"))
    assert "check OK" in out
    env = captured["env"]
    assert env["OSS_SHARE_ENV"] == str(tmp_path / "env")  # 优先级确定,不吃 skill 内嵌 .env
    if USER_SITE.is_dir():
        assert env["PYTHONPATH"].startswith(str(USER_SITE))  # 前置注入
        assert env["PYTHONPATH"].endswith("/inherited")  # 继承值不丢(B7)


def test_sharer走admin统一通道_不自拼env(tmp_path: Path, monkeypatch):
    """B1:业务分享与控制台测试同一配置源——sharer 只调 run_cli,不自行拼 env。"""
    from infrastructure import oss_share

    class _FakeAdmin:
        def __init__(self) -> None:
            self.calls: list[tuple] = []

        def resolve_cli(self) -> str:
            return "/fake/oss-share"

        async def run_cli(self, *args: str) -> str:
            self.calls.append(args)
            return "https://bucket.example.com/x.md\n"

    fake = _FakeAdmin()
    monkeypatch.setattr(oss_share, "OssAdmin", lambda: fake)
    url = asyncio.run(oss_share.OssShareSharer().share("长文内容"))
    assert url == "https://bucket.example.com/x.md"
    assert fake.calls and fake.calls[0][0] == "pub"  # 走统一通道


def test_install进行中拒绝并发(tmp_path: Path):
    adm = OssAdmin(managed_env=tmp_path / "env")
    adm.installing = True
    ok, msg = adm.install()
    assert ok is False and "进行中" in msg


def test_test通路失败_last_test留痕(tmp_path: Path, monkeypatch):
    adm = OssAdmin(managed_env=tmp_path / "env")

    async def boom(*args: str) -> str:
        raise RuntimeError("连接超时")

    monkeypatch.setattr(adm, "run_cli", boom)
    res = asyncio.run(adm.test())
    assert res["ok"] is False and "连接超时" in res["detail"]
    assert adm.last_test["ok"] is False  # 留痕:事后可查


def test_probe_deps_用户站点不硬编码版本号(tmp_path: Path):
    """B3:探测路径与 USER_SITE 同源,python 升级不再装齐了还显示 ✗。"""
    import infrastructure.oss_admin as m

    adm = OssAdmin(managed_env=tmp_path / "env")
    deps = adm._probe_deps()
    assert set(deps) == {"cli", "cli_path", "oss2"}
    src = Path(m.__file__).read_text(encoding="utf-8")
    assert src.count('"python3.12"') == 0  # 硬编码清零:探测/PYTHONPATH 全走 USER_SITE
