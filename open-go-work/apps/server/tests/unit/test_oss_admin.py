"""OSS 管理四件套用例:密钥文件纪律 / 掩码 / 统一 CLI 注入 / 并发拒 / 失败留痕。

账本 G4:此前零测试——密钥处理是 SaaS 化配置入口的凭据泄露面,回归防线必须有。
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

from infrastructure.oss_admin import OSS_SHARE_SCRIPT, OssAdmin, _parse_env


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


def test_run_cli统一注入_OSS_SHARE_ENV_服务解释器跑仓库内脚本(tmp_path: Path, monkeypatch):
    """B1 核心:管理文件存在时显式指路;脚本随仓库、依赖随服务 venv(不再借用户站点)。"""
    adm = OssAdmin(managed_env=tmp_path / "env")
    adm.save("AK", "SK", "b", "e")
    captured: dict = {}

    async def fake_exec(*args: str, **kw: object) -> _FakeProc:
        captured["argv"], captured["env"] = list(args), kw.get("env")
        return _FakeProc(b"[oss-share] check OK\n")

    monkeypatch.setattr(
        "infrastructure.oss_admin.asyncio.create_subprocess_exec", fake_exec)

    out = asyncio.run(adm.run_cli("check"))
    assert "check OK" in out
    assert captured["argv"] == [sys.executable, str(OSS_SHARE_SCRIPT), "check"]
    assert captured["env"]["OSS_SHARE_ENV"] == str(tmp_path / "env")  # 不吃 skill 内嵌 .env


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


def test_should_report_bundled_deps_when_probing(tmp_path: Path):
    """oss-share 纳入本体:脚本在仓库 packs/platform,oss2 是服务依赖(uv sync 即齐)。

    末行的存在性断言是 2026-12-07 实案加的:platform 合并当天脚本被搬走而
    本常量没跟——上面几行跟着常量走全绿,线上测通路才炸(设置页「脚本缺失」)。
    以后常量指错位置,这条第一时间红。"""
    deps = OssAdmin(managed_env=tmp_path / "env")._probe_deps()
    assert set(deps) == {"cli", "cli_path", "oss2"}
    assert deps["cli"] is True and deps["cli_path"] == str(OSS_SHARE_SCRIPT)
    assert deps["oss2"]
    assert OSS_SHARE_SCRIPT.is_file(), f"常量漂移:脚本不在 {OSS_SHARE_SCRIPT}"


def test_should_report_ready_without_installing_when_deps_bundled(tmp_path: Path):
    ok, msg = OssAdmin(managed_env=tmp_path / "env").install()
    assert ok is True and "依赖已齐" in msg


def test_should_kill_child_when_run_cli_times_out(tmp_path: Path, monkeypatch):
    """超时必须收尸:不 kill 不 wait 会累积孤儿进程(12-05 审计同类问题)。"""

    class _Hang(_FakeProc):
        killed = False

        async def communicate(self):
            await asyncio.sleep(10)
            return b"", b""

        def kill(self) -> None:
            _Hang.killed = True

        async def wait(self) -> int:
            return -9

    async def fake_exec(*args: str, **kw: object) -> _Hang:
        return _Hang()

    monkeypatch.setattr(
        "infrastructure.oss_admin.asyncio.create_subprocess_exec", fake_exec)
    with pytest.raises(RuntimeError, match="超时"):
        asyncio.run(OssAdmin(managed_env=tmp_path / "env").run_cli("check", timeout=0.05))
    assert _Hang.killed
