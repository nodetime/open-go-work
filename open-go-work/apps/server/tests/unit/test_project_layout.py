"""三流布局用例:播种幂等 / 附件搬运语义(账本 G1:此前零单测)。

搬运语义是用户文件的安全线:移动出错即丢附件,同秒并发静默覆盖、
symlink 混入、跨设备 rename 都是账本点名过的坑。
"""
from __future__ import annotations

from pathlib import Path

from infrastructure.project_layout import ProjectAssetManager, seed_project_layout


def test_播种幂等_不覆盖已有AGENTSmd(tmp_path: Path):
    root = tmp_path / "p1"
    seed_project_layout(root, "demo")
    am = root / "AGENTS.md"
    am.write_text("# 用户已改写\n", encoding="utf-8")
    seed_project_layout(root, "demo")  # 重复播种
    assert am.read_text(encoding="utf-8") == "# 用户已改写\n"
    for d in ("uploads", "deliver", "tmp", "repos"):
        assert (root / d).is_dir()


def test_项目名换行压平_不注入伪造段落(tmp_path: Path):
    seed_project_layout(tmp_path / "p", "恶\n意\n# 伪标题")
    body = (tmp_path / "p" / "AGENTS.md").read_text(encoding="utf-8")
    assert "恶 意 # 伪标题" in body
    assert "\n# 伪标题" not in body  # 未产生伪造的标题段落


def test_adopt_搬运进uploads_时间戳前缀保原名_移动语义(tmp_path: Path):
    staging = tmp_path / "staging"
    staging.mkdir()
    src = staging / "photo.jpg"
    src.write_bytes(b"x")
    m = ProjectAssetManager(staging)
    out = m.adopt_uploads(str(tmp_path / "proj"), [str(src)])
    name = Path(out[0]).name
    assert name.endswith("_photo.jpg")
    assert not src.exists()  # 移动语义:源已不在
    assert (tmp_path / "proj" / "uploads" / name).read_bytes() == b"x"


def test_多文件加序号(tmp_path: Path):
    staging = tmp_path / "s"
    staging.mkdir()
    a, b = staging / "a.png", staging / "b.png"
    a.write_bytes(b"1")
    b.write_bytes(b"2")
    m = ProjectAssetManager(staging)
    out = m.adopt_uploads(str(tmp_path / "p"), [str(a), str(b)])
    names = [Path(x).name for x in out]
    assert names[0].endswith("_0_a.png") and names[1].endswith("_1_b.png")


def test_同秒同名碰撞_序号防覆盖(tmp_path: Path, monkeypatch):
    """占位原子防覆盖:目标名已占时换 seq 名,先落盘者绝不被覆盖。"""
    import infrastructure.project_layout as pl

    monkeypatch.setattr(pl, "to_display",
                        lambda dt, fmt="%Y%m%d%H%M%S": "20260101000000")
    staging = tmp_path / "s"
    staging.mkdir()
    m = ProjectAssetManager(staging)

    s1 = staging / "a.png"
    s1.write_bytes(b"first")
    out1 = m.adopt_uploads(str(tmp_path / "p"), [str(s1)])
    assert Path(out1[0]).name == "20260101000000_0_a.png"

    s2 = staging / "a.png"  # 同名新文件,同"秒"
    s2.write_bytes(b"second")
    out2 = m.adopt_uploads(str(tmp_path / "p"), [str(s2)])
    assert Path(out2[0]).name == "20260101000000_0_1_a.png"  # seq 让位
    up = tmp_path / "p" / "uploads"
    assert (up / "20260101000000_0_a.png").read_bytes() == b"first"  # 先到者无损
    assert (up / "20260101000000_0_1_a.png").read_bytes() == b"second"


def test_symlink与不存在拒搬_原样透传(tmp_path: Path):
    """指向暂存区的符号链接不搬本体(清理后不留悬空链接)。"""
    staging = tmp_path / "s"
    staging.mkdir()
    real = tmp_path / "outside.txt"
    real.write_bytes(b"o")
    link = staging / "link.txt"
    link.symlink_to(real)
    ghost = staging / "ghost.txt"
    m = ProjectAssetManager(staging)
    out = m.adopt_uploads(str(tmp_path / "p"), [str(link), str(ghost), "not-a-path"])
    assert out == (str(link), str(ghost), "not-a-path")
    assert link.is_symlink()  # 链接本体未被搬走


def test_非暂存区路径原样透传(tmp_path: Path):
    staging = tmp_path / "s"
    staging.mkdir()
    m = ProjectAssetManager(staging)
    out = m.adopt_uploads(str(tmp_path / "p"), ["/etc/hostname"])
    assert out == ("/etc/hostname",)


def test_播种注入项目级hooks_单源链接只读(tmp_path: Path):
    """ADR-003 二期:项目 .claude/ 内放只读符号链接,command 指链接。"""
    import json

    from infrastructure.project_layout import _HOOK_SCRIPT

    root = tmp_path / "p"
    seed_project_layout(root, "x")
    # 项目内链接存在且指向平台本体(单源)
    link = root / ".claude" / "hooks" / "wf_event.py"
    assert link.is_symlink() and link.resolve() == _HOOK_SCRIPT.resolve()
    cfg = json.loads((root / ".claude" / "settings.json").read_text(encoding="utf-8"))
    posts = cfg["hooks"]["PostToolUse"]
    assert posts[-1]["hooks"][0]["command"] == str(link)  # command 指项目内链接
    assert not _HOOK_SCRIPT.stat().st_mode & 0o222  # 本体只读(误改防呆)

    # 旧 sh 条目被迁移清理;重复播种幂等;用户自定义保留
    posts.insert(0, {"matcher": "Bash", "hooks": [{"type": "command", "command": "/mine.sh"}]})
    posts.append({"matcher": "Workflow|Agent",
                  "hooks": [{"type": "command", "command": "/old/wf_event.sh"}]})
    (root / ".claude" / "settings.json").write_text(json.dumps(cfg), encoding="utf-8")
    seed_project_layout(root, "x")
    posts2 = json.loads(
        (root / ".claude" / "settings.json").read_text(encoding="utf-8")
    )["hooks"]["PostToolUse"]
    assert len(posts2) == 2  # 自定义 + 新条目(sh 历史条目已清、不重复注入)
    assert posts2[0]["matcher"] == "Bash"

    # 已有损坏配置:跳过不炸,播种其余部分照常
    (root / ".claude" / "settings.json").write_text("{oops", encoding="utf-8")
    seed_project_layout(root, "x")  # 不抛即通过
