"""skill 资产备份闭环(ADR-005 同期:防失传)。

打包 ~/.claude/skills(排除 .env 密钥/__pycache__/缓存)→ oss-share 上传
私有对象(180 天 TTL)→ 记录到 ~/.config/open-go-work/skill-backup.json。
恢复无 UI:下载对象 tar 解回即可(文档一行命令)。"""
from __future__ import annotations

import asyncio
import json
import shutil
import tarfile
import tempfile
import time
from pathlib import Path

_EXCLUDE_DIRS = {"__pycache__", "node_modules", ".git"}
_EXCLUDE_FILES = {".env"}


def _skills_dir() -> Path:
    return Path.home() / ".claude" / "skills"


def _record_path() -> Path:
    return Path.home() / ".config" / "open-go-work" / "skill-backup.json"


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
    # 12-05 审计修复:临时目录零清理(/tmp 实测累积 150 个 skills-bak-*)——
    # 上传完 finally 连包带目录清掉;上传中崩溃留给下次 backup() 顺手扫尾
    tmp_dir = packed.parent
    try:
        return await _backup_upload(packed, t0)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


async def _backup_upload(packed: Path, t0: float) -> dict:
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

# ---- 详情与比对恢复 ----------------------------------------------------
def build_manifest() -> list[dict]:
    """每个 skill 的文件数/字节数(备份详情口数据源;排除规则同打包)。"""
    out: list[dict] = []
    if not _skills_dir().is_dir():
        return out
    for d in sorted(_skills_dir().iterdir()):
        if not d.is_dir() or d.name in _EXCLUDE_DIRS:
            continue
        files = size = 0
        for f in d.rglob("*"):
            rel = f.relative_to(_skills_dir())
            if f.is_file() and not any(
                    p in _EXCLUDE_DIRS for p in rel.parts) and f.name not in _EXCLUDE_FILES:
                files += 1
                size += f.stat().st_size
        out.append({"name": d.name, "files": files, "size_bytes": size})
    return out


def _safe_members(tar: tarfile.TarFile) -> list[tarfile.TarInfo]:
    """包内条目防穿越:只收 skills/ 前缀且无 .. 的相对路径。"""
    out = []
    for m in tar.getmembers():
        parts = Path(m.name).parts
        if parts and parts[0] == "skills" and ".." not in parts and not m.isdev():
            out.append(m)
    return out


def _rel(m: tarfile.TarInfo) -> Path:
    return Path(*Path(m.name).parts[1:])


async def fetch_backup() -> Path:
    """按记录里的签名 URL 拉最新备份到临时文件(无 URL/下载失败即报错)。"""
    import httpx

    rec = last_backup()
    url = rec.get("url", "")
    if not url:
        raise RuntimeError("没有备份记录,先备份再恢复")
    dest = Path(tempfile.mkdtemp(prefix="skills-restore-")) / "skills.tar.gz"
    async with httpx.AsyncClient(timeout=60) as c:
        r = await c.get(url)
        r.raise_for_status()
        dest.write_bytes(r.content)
    return dest


def restore_plan(archive: Path) -> dict:
    """比对备份与本地:backup_only(可恢复)/differs(内容不同)/local_only(不动)。"""
    items = []
    with tarfile.open(archive) as t:
        backup = {str(_rel(m)): m for m in _safe_members(t) if m.isfile()}
    local: set[str] = set()
    if _skills_dir().is_dir():
        for f in _skills_dir().rglob("*"):
            rel = f.relative_to(_skills_dir())
            if f.is_file() and not any(
                    p in _EXCLUDE_DIRS for p in rel.parts) and f.name not in _EXCLUDE_FILES:
                local.add(str(rel))
    import hashlib

    for b_rel, m in sorted(backup.items()):
        lf = _skills_dir() / b_rel
        if not lf.exists():
            items.append({"path": b_rel, "status": "backup_only",
                          "size": m.size})
        else:
            with tarfile.open(archive) as t:
                fobj = t.extractfile(m)
                bhash = hashlib.sha256(fobj.read() if fobj else b"").hexdigest()
            lhash = hashlib.sha256(lf.read_bytes()).hexdigest()
            items.append({"path": b_rel, "status": "same" if bhash == lhash else "differs",
                          "size": m.size})
    for l_rel in sorted(local - set(backup)):
        items.append({"path": l_rel, "status": "local_only", "size": 0})
    return {"items": items}


def restore_selected(archive: Path, rel_paths: list[str]) -> int:
    """只恢复选中项;被覆盖的本地原件先快照到 restore-snapshots/<ts>/。"""
    want = set(rel_paths)
    snap_root = _record_path().parent / "restore-snapshots" / time.strftime("%Y%m%d-%H%M%S")
    done = 0
    with tarfile.open(archive) as t:
        for m in _safe_members(t):
            rel = str(_rel(m))
            if rel not in want or not m.isfile():
                continue
            dest = _skills_dir() / rel
            if dest.exists():  # 先快照原件
                (snap_root / rel).parent.mkdir(parents=True, exist_ok=True)
                dest.replace(snap_root / rel)
            else:
                dest.parent.mkdir(parents=True, exist_ok=True)
            fobj = t.extractfile(m)
            if fobj is None:
                continue
            dest.write_bytes(fobj.read())
            done += 1
    return done
