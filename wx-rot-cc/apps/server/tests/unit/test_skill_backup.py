"""skill 资产备份闭环:打包(排除密钥/缓存)+ 上传 + 记录。"""
import json
import tarfile
from pathlib import Path

from infrastructure.skill_backup import pack_skills


def _mk_skills(root: Path) -> Path:
    s = root / ".claude" / "skills"
    (s / "one-take/scripts").mkdir(parents=True)
    (s / "one-take/SKILL.md").write_text("# one-take", encoding="utf-8")
    (s / "oss-share/scripts").mkdir(parents=True)
    (s / "oss-share/scripts/.env").write_text("OSS_SECRET_ACCESS_KEY=leak!", encoding="utf-8")
    (s / "oss-share/scripts/__pycache__").mkdir()
    (s / "oss-share/scripts/__pycache__/x.pyc").write_text("pyc", encoding="utf-8")
    return s


def test_打包排除密钥与缓存(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    _mk_skills(tmp_path)
    out = pack_skills()
    assert out.exists() and out.suffix == ".gz"
    names = tarfile.open(out).getnames()
    joined = "\n".join(names)
    assert "one-take/SKILL.md" in joined
    assert ".env" not in joined  # 密钥绝不进包
    assert "__pycache__" not in joined


def test_空目录返回路径仍有效(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    out = pack_skills()
    assert out.exists()  # 空包也成(校验可解)
