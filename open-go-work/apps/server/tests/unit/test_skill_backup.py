"""skill 资产备份闭环:打包(排除密钥/缓存)+ 上传 + 记录。"""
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
    with tarfile.open(out) as _tar:
        names = _tar.getnames()
    joined = "\n".join(names)
    assert "one-take/SKILL.md" in joined
    assert ".env" not in joined  # 密钥绝不进包
    assert "__pycache__" not in joined


def test_空目录返回路径仍有效(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    out = pack_skills()
    assert out.exists()  # 空包也成(校验可解)


def test_打包附manifest(tmp_path, monkeypatch):
    """manifest:每个 skill 的文件数/大小,备份详情口的数据源。"""
    from infrastructure import skill_backup as sb
    monkeypatch.setenv("HOME", str(tmp_path))
    _mk_skills(tmp_path)

    class _FakeOSS:
        pass

    # pack 出 manifest
    m = sb.build_manifest()
    names = {e["name"] for e in m}
    assert "one-take" in names and "oss-share" in names
    ot = next(e for e in m if e["name"] == "one-take")
    assert ot["files"] >= 1 and ot["size_bytes"] > 0


def test_恢复比对_三态分类(tmp_path, monkeypatch):
    """plan:backup_only(可恢复)/ differs(两边不同)/ local_only(本地新,不动)。"""
    from infrastructure import skill_backup as sb
    home = tmp_path
    monkeypatch.setenv("HOME", str(home))
    _mk_skills(home)  # 本地:one-take/SKILL.md + oss-share(带 .env)
    # 造一个"备份 tar":one-take/SKILL.md 内容不同 + one-take/NEW.md 备份独有
    bak = home / "bak.tar.gz"
    import io
    import tarfile as tf
    with tf.open(bak, "w:gz") as t:
        md = tf.TarInfo("skills/one-take/SKILL.md")
        data = b"# changed in backup"
        md.size = len(data)
        t.addfile(md, io.BytesIO(data))
        md2 = tf.TarInfo("skills/one-take/NEW.md")
        d2 = b"backup only"
        md2.size = len(d2)
        t.addfile(md2, io.BytesIO(d2))
    plan = sb.restore_plan(bak)
    by = {p["path"]: p["status"] for p in plan["items"]}
    assert by["one-take/SKILL.md"] == "differs"
    assert by["one-take/NEW.md"] == "backup_only"
    assert by.get("oss-share/scripts/oss-share.py", "local_only") == "local_only"


def test_恢复_只动选中且先快照(tmp_path, monkeypatch):
    """restore(paths):仅恢复选中;被覆盖的本地文件先进快照目录。"""
    import io
    import tarfile as tf

    from infrastructure import skill_backup as sb
    home = tmp_path
    monkeypatch.setenv("HOME", str(home))
    sk = _mk_skills(home)
    bak = home / "bak.tar.gz"
    with tf.open(bak, "w:gz") as t:
        md = tf.TarInfo("skills/one-take/SKILL.md")
        data = b"# from backup"
        md.size = len(data)
        t.addfile(md, io.BytesIO(data))
    done = sb.restore_selected(bak, ["one-take/SKILL.md"])
    assert done == 1
    assert (sk / "one-take/SKILL.md").read_text(encoding="utf-8") == "# from backup"
    snap = list((home / ".config/open-go-work/restore-snapshots").glob("*/one-take/SKILL.md"))
    assert snap and snap[0].read_text(encoding="utf-8") == "# one-take"  # 原件已快照
    # 未选中的不被波及
    assert (sk / "oss-share/scripts/.env").exists()


async def test_should_upload_via_oss_admin_when_backing_up(tmp_path, monkeypatch):
    from infrastructure import skill_backup as sb

    calls: list[tuple] = []

    class _FakeAdmin:
        async def run_cli(self, *args: str, timeout: float = 60.0) -> str:
            calls.append(args)
            return "https://bucket.example.com/skills-latest.tar.gz\n"

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(sb, "OssAdmin", lambda: _FakeAdmin())
    packed = tmp_path / "x.tar.gz"
    packed.write_bytes(b"x")
    rec = await sb._backup_upload(packed, 0.0)
    assert rec["url"].startswith("https://") and calls[0][0] == "pub"
