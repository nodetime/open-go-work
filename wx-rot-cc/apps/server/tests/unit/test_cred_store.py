"""凭证存取:~/.config/wxrot/credentials.json 读写 + 掩码 + 迁移兼容。

凭证三件:zhihu(z_c0)/ zhipu(API key)/ oss(AK+SK 成对)。"""
import json
from pathlib import Path

from infrastructure.cred_store import (
    CredStore, mask, read_credential, write_credential,
)


def test_读写轮转(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    st = CredStore()
    write_credential("zhihu_zc0", "abc123def456")
    assert read_credential("zhihu_zc0") == "abc123def456"
    # 落盘在约定位置,JSON 形态
    p = tmp_path / ".config/wxrot/credentials.json"
    assert json.loads(p.read_text(encoding="utf-8"))["zhihu_zc0"] == "abc123def456"


def test_读未知凭证返回空(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    assert read_credential("nope") == ""


def test_掩码_短值全星_长值留头尾(tmp_path):
    assert mask("") == ""
    assert mask("short") == "*****"
    assert mask("LTAI5t8VxzmmSw4UmsBMmGVb") == "LTAI****mGVb"


def test_旧cookie文件迁移兼容(tmp_path, monkeypatch):
    """存量 z_c0 在 ~/.claude/.zhihu-cookie:读时自动接管(不搬文件,读序兼容)。"""
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude/.zhihu-cookie").write_text("legacy_zc0\n", encoding="utf-8")
    assert read_credential("zhihu_zc0") == "legacy_zc0"


def test_新值优先生于旧文件(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude/.zhihu-cookie").write_text("old\n", encoding="utf-8")
    write_credential("zhihu_zc0", "new")
    assert read_credential("zhihu_zc0") == "new"


def test_zhipu读兼容server_env(tmp_path, monkeypatch):
    """存量智谱 key 在 server .env:读序兼容;写时同步回写 .env(轮换闭环)。"""
    import os
    monkeypatch.setenv("HOME", str(tmp_path))
    server_env = tmp_path / "server.env"
    server_env.write_text("WXROT_ZHIPU_API_KEY=envkey123\n", encoding="utf-8")
    import infrastructure.cred_store as cs
    cs._SERVER_ENV = server_env
    assert read_credential("zhipu_key") == "envkey123"
    write_credential("zhipu_key", "newkey456")
    assert read_credential("zhipu_key") == "newkey456"
    assert "WXROT_ZHIPU_API_KEY=newkey456" in server_env.read_text(encoding="utf-8")


def test_oss读兼容oss_share_env(tmp_path, monkeypatch):
    """存量 OSS AK 在 oss-share scripts/.env:读序兼容(改值才进 credentials.json)。"""
    monkeypatch.setenv("HOME", str(tmp_path))
    envp = tmp_path / ".claude/skills/oss-share/scripts/.env"
    envp.parent.mkdir(parents=True)
    envp.write_text("OSS_ACCESS_KEY_ID=LTAIlegacy\nOSS_SECRET_ACCESS_KEY=sklegacy\n", encoding="utf-8")
    assert read_credential("oss_ak") == "LTAIlegacy"
    assert read_credential("oss_secret") == "sklegacy"


def test_langfuse动态键_读写清除(tmp_path, monkeypatch):
    """langfuse:{项目id}:pk/sk 动态键族:白名单外的前缀拒绝,合法族可写读清。"""
    import infrastructure.cred_store as cs
    monkeypatch.setattr(cs, "_path", lambda: tmp_path / "credentials.json")

    cs.write_credential("langfuse:3:pk", "pk-lf-abc")
    cs.write_credential("langfuse:3:sk", "sk-lf-xyz")
    assert cs.read_credential("langfuse:3:pk") == "pk-lf-abc"
    assert cs.read_credential("langfuse:3:sk") == "sk-lf-xyz"

    cs.write_credential("langfuse:3:pk", "")  # 空值=清除
    assert cs.read_credential("langfuse:3:pk") == ""

    import pytest
    with pytest.raises(KeyError):
        cs.write_credential("langfuse:3:other", "x")   # 族内只认 pk/sk 尾缀
    with pytest.raises(KeyError):
        cs.write_credential("foo:3:pk", "x")           # 非 langfuse 前缀拒绝
