"""skill 资产备份闭环(ADR-005 同期:防失传)。

打包 ~/.claude/skills(排除 .env 密钥/__pycache__/缓存)→ oss-share 上传
私有对象(180 天 TTL)→ 记录到 ~/.config/wxrot/skill-backup.json。
恢复无 UI:下载对象 tar 解回即可(文档一行命令)。"""
from __future__ import annotations

import asyncio
import json
import subprocess
import tarfile
import tempfile
import time
from pathlib import Path

_EXCLUDE_DIRS = {"__pycache__", "node_modules", ".git"}
_EXCLUDE_FILES = {".env"}


def _skills_dir() -> Path:
    return Path.home() / ".claude" / "skills"


def _record_path() -> Path:
    return Path.home() / ".config" / "wxrot" / "skill-backup.json"


def _filter(tarinfo: tarfile.TarInfo) -> tarfile.TarInfo | None:
    parts = Path(tarinfo.name).parts
    if any(p in _EXCLUDE_DIRS for p in parts):
        return None
    if Path(tarinfo.name).name in _EXCLUDE_FILES:
        return None
    return tarinfo


def pack_skills(out: Path | None = None) -> Path:
    """打 tar.gz(排除密钥/缓存);调用方负责上传与记录。"""
    out = out or Path(tempfile.mkdtemp(prefix="skills-bak-")) / "skills.tar.gz"
    out.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(out, "w:gz") as t:
        if _skills_dir().is_dir():
            t.add(str(_skills_dir()), arcname="skills", filter=_filter)
        else:  # 空也成包(可校验可解)
            t.addfile(tarfile.TarInfo("skills/"))
    return out


def last_backup() -> dict:
    try:
        return json.loads(_record_path().read_text(encoding="utf-8"))
    except Exception:
        return {}


async def backup() -> dict:
    """一键闭环:打包 → oss-share pub(私有 180 天)→ 记录。"""
    t0 = time.time()
    packed = pack_skills()
    key = f"share/skill-assets/skills-{time.strftime('%Y%m%d-%H%M')}.tar.gz"
    script = Path.home() / ".claude/skills/oss-share/scripts/oss-share.py"
    p = await asyncio.create_subprocess_exec(
        "/usr/bin/python3", str(script), "pub", str(packed),
        "--name", "skills-latest.tar.gz", "--ttl", "15552000",
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    out, _ = await asyncio.wait_for(p.communicate(), timeout=120)
    text = (out or b"").decode(errors="replace")
    if p.returncode != 0:
        raise RuntimeError(f"上传失败:{text[-300:]}")
    url = ""
    for line in text.splitlines():
        if "https://" in line:
            url = line.strip()
            break
    rec = {"time": time.strftime("%Y-%m-%d %H:%M"),
           "size_kb": packed.stat().st_size // 1024,
           "cost_sec": round(time.time() - t0, 1), "url": url}
    _record_path().parent.mkdir(parents=True, exist_ok=True)
    _record_path().write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
    return rec
