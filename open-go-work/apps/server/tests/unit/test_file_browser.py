"""SafeFileBrowser 用例:项目工作区文件管理(浏览/读写/删/建/存),红线是越界拒绝。

覆盖:列表排序与上限、文本/图片/二进制三态读、64KB 截断、写保存、递归删、
mkdir、字节保存(上传);../ 与 symlink 逃逸一律 PermissionError。
"""
from __future__ import annotations

from pathlib import Path

import pytest

from infrastructure.files import SafeFileBrowser


@pytest.fixture()
def root(tmp_path: Path) -> Path:
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "a.txt").write_text("hello", encoding="utf-8")
    (tmp_path / "docs" / "子目录").mkdir()
    (tmp_path / "b.md").write_text("# 标题", encoding="utf-8")
    (tmp_path / "img.png").write_bytes(b"\x89PNG\r\n\x1a\n fake")
    (tmp_path / "bin.dat").write_bytes(b"\x00\x01\x02")
    return tmp_path


def br(root: Path) -> SafeFileBrowser:
    return SafeFileBrowser(root)


def test_列表目录优先_含点文件与中文(root):
    entries = br(root).list_dir("docs")
    assert [e.name for e in entries] == ["子目录", "a.txt"]  # 目录在前,名称排序
    assert entries[0].is_dir is True and entries[1].size == 5


def test_列表上限500(root):
    for i in range(505):
        (root / f"f{i}.txt").write_text("x", encoding="utf-8")
    assert len(br(root).list_dir("")) == 500


def test_读文本_图片_二进制三态(root):
    b = br(root)
    t = b.read_file("docs/a.txt")
    assert (t.encoding, t.content, t.truncated) == ("text", "hello", False)
    img = b.read_file("img.png")
    assert img.encoding == "image" and img.content.startswith("data:image/png;base64,")
    bi = b.read_file("bin.dat")
    assert bi.encoding == "binary" and bi.content == ""


def test_读超长文本截断(root):
    (root / "big.txt").write_text("字" * 70000, encoding="utf-8")
    r = br(root).read_file("big.txt")
    assert r.truncated is True and len(r.content) < 70000


def test_写保存与读回_自动建父目录(root):
    b = br(root)
    b.write_text("docs/new/n.txt", "内容")
    assert (root / "docs" / "new" / "n.txt").read_text(encoding="utf-8") == "内容"


def test_字节保存上传(root):
    b = br(root)
    b.save_bytes("up/图.png", b"\x89PNG fake")
    assert (root / "up" / "图.png").read_bytes() == b"\x89PNG fake"


def test_mkdir与递归删(root):
    b = br(root)
    b.mkdir("x/y")
    assert (root / "x" / "y").is_dir()
    b.delete("x")
    assert not (root / "x").exists()
    b.delete("docs/a.txt")
    assert not (root / "docs" / "a.txt").exists()


def test_不存在与读目录报错(root):
    b = br(root)
    with pytest.raises(FileNotFoundError):
        b.read_file("nope.txt")
    with pytest.raises(IsADirectoryError):
        b.read_file("docs")


def test_路径穿越与symlink逃逸一律拒绝(root):
    b = br(root)
    outside = root.parent / "secret.txt"
    outside.write_text("s", encoding="utf-8")
    (root / "link").symlink_to(root.parent)
    for fn in (
        lambda: b.read_file("../secret.txt"),
        lambda: b.write_text("../w.txt", "x"),
        lambda: b.delete("../docs"),
        lambda: b.read_file("link/secret.txt"),
        lambda: b.save_bytes("../up.bin", b"x"),
        lambda: b.delete("link"),
    ):
        with pytest.raises(PermissionError):
            fn()
    assert outside.exists()  # 越界操作全部未生效


def test_项目内hook链接可读_穿越仍拒_写入被只读兜底(tmp_path):
    """ADR-003 单源模式:链接 resolve 出项目外,精确白名单放行读取。"""
    import pytest as _pytest

    from infrastructure.files import SafeFileBrowser
    from infrastructure.project_layout import seed_project_layout

    root = tmp_path / "proj"
    seed_project_layout(root, "t")
    fb = SafeFileBrowser(root)
    # 读链接:内容即平台本体
    body = fb.read_file(".claude/hooks/wf_event.py")
    # 断言用正文真实存在的词("wf_event" 只在文件名,正文没有)
    assert body.encoding == "text" and "唤醒服务" in body.content
    # 通用穿越照旧拒绝
    with _pytest.raises(PermissionError):
        fb._resolve("../etc/passwd")
    with _pytest.raises(PermissionError):
        fb._resolve(".claude/../../../etc/passwd")
    # 写入:本体 555 无写位,OS 物理拒绝。root 无视权限位会真写穿到仓库里的
    # hooks/wf_event.py(2026-12-07 本地 root 跑全量实案),故 root 下跳过此断言
    import os as _os

    if _os.geteuid() == 0:
        return
    with _pytest.raises(PermissionError):
        fb.write_text(".claude/hooks/wf_event.py", "改我试试")
