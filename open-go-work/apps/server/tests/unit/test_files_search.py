"""文件搜索(2026-12-06,学 Orca #56404 双链路设计)的浏览器层测试。

覆盖:文件名排序三档、大小写不敏感、空查询、忽略目录跳过(.claude 保留)、
命中上限 truncated、walk 预算耗尽 partial(「无结果不可信」)、全文搜索的
行号/大小写/二进制与后缀跳过/短查询拒绝/单文件与全局上限。
API 层(鉴权/404/响应形状)在 test_api_files.py。
"""
from __future__ import annotations

import pytest

from infrastructure.files import SafeFileBrowser


@pytest.fixture()
def tree(tmp_path):
    """造一棵小树:普通文件/子目录/忽略目录/.claude(保留)/二进制/大文件。"""
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("print('hi')\nTODO: fix\n", encoding="utf-8")
    (tmp_path / "README.md").write_text("# readme\nsee TODO in src\n", encoding="utf-8")
    (tmp_path / "NOTES-app.txt").write_text("app notes\n", encoding="utf-8")
    (tmp_path / "sub_app").mkdir()
    (tmp_path / "sub_app" / "app.py").write_text("x\n" * 30 + "todo here\n", encoding="utf-8")
    # 忽略目录:内容不该被搜到
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "app.js").write_text("app in node_modules\n", encoding="utf-8")
    # .claude 不在忽略名单(ADR-003:用户要能核对 hooks)
    (tmp_path / ".claude" / "settings.json").parent.mkdir()
    (tmp_path / ".claude" / "settings.json").write_text('{"app": 1}\n', encoding="utf-8")
    # 二进制(NUL)与黑名单后缀:全文不扫
    (tmp_path / "blob.bin").write_bytes(b"todo\x00todo")
    (tmp_path / "pic.png").write_bytes(b"todo")
    return tmp_path


# ------------------------------------------------------------ search_names


def test_names_ranking_three_tiers(tree):
    """basename 前缀 < basename 包含 < 路径包含,同级路径字典序。"""
    r = SafeFileBrowser(tree).search_names("app")
    paths = [i.path for i in r.items]
    # 档 0:README 无关;src/app.py、sub_app/app.py 是 basename 前缀命中
    # sub_app 目录本身是档 1(basename 包含);NOTES-app.txt 档 1
    # node_modules/app.js 不出现(忽略目录)
    assert "src/app.py" in paths
    assert "sub_app/app.py" in paths
    assert "sub_app" in paths
    assert "NOTES-app.txt" in paths
    assert not any(p.startswith("node_modules") for p in paths)
    # 前缀档在包含档之前
    assert paths.index("src/app.py") < paths.index("NOTES-app.txt")


def test_names_case_insensitive_and_empty(tree):
    b = SafeFileBrowser(tree)
    assert [i.path for i in b.search_names("APP").items] == [
        i.path for i in b.search_names("app").items
    ]
    assert b.search_names("").items == ()
    assert b.search_names("   ").items == ()


def test_names_claude_kept_and_dirs_flagged(tree):
    r = SafeFileBrowser(tree).search_names("settings")
    assert [i.path for i in r.items] == [".claude/settings.json"]
    r2 = SafeFileBrowser(tree).search_names("sub_app")
    dirs = {i.path: i.is_dir for i in r2.items}
    assert dirs.get("sub_app") is True
    assert dirs.get("sub_app/app.py") is False


def test_names_truncated_and_partial(tmp_path, monkeypatch):
    """命中超上限→truncated;walk 预算耗尽→partial(即使零命中)。"""
    import infrastructure.files as F

    for i in range(5):
        (tmp_path / f"hit{i}.txt").write_text("", encoding="utf-8")
        (tmp_path / f"dir{i}").mkdir()
    b = SafeFileBrowser(tmp_path)
    monkeypatch.setattr(F, "SEARCH_ITEM_LIMIT", 3)
    r = b.search_names("hit")
    assert r.truncated is True
    assert len(r.items) == 3
    assert r.partial is False
    # 预算耗尽:走不完树 → partial=True(此时哪怕 0 命中也不是「无结果」)
    monkeypatch.setattr(F, "SEARCH_WALK_BUDGET", 2)
    r2 = b.search_names("zzz-nothing")
    assert r2.partial is True
    assert r2.items == ()
    assert r2.truncated is False


# ------------------------------------------------------------ search_text


def test_grep_basic_lineno_and_case(tree):
    """命中带 1-based 行号;大小写不敏感。"""
    r = SafeFileBrowser(tree).search_text("todo")
    hits = {(h.path, h.line) for h in r.hits}
    assert ("src/app.py", 2) in hits          # TODO: fix 在第 2 行
    assert ("README.md", 2) in hits           # see TODO in src
    assert ("sub_app/app.py", 31) in hits     # 第 31 行 todo here
    assert not any("node_modules" in p for p, _ in hits)   # 忽略目录不扫
    assert not any("blob.bin" in p or "pic.png" in p for p, _ in hits)  # 二进制/后缀跳过


def test_grep_short_query_rejected(tree):
    """<2 字符直接空结果(与 Orca 同阈)。"""
    r = SafeFileBrowser(tree).search_text("t")
    assert r.hits == ()
    assert r.truncated is False


def test_grep_caps(tmp_path, monkeypatch):
    """单文件上限与全局上限都置 truncated。"""
    import infrastructure.files as F

    (tmp_path / "a.txt").write_text("needle\n" * 10, encoding="utf-8")
    (tmp_path / "b.txt").write_text("needle\n" * 3, encoding="utf-8")
    b = SafeFileBrowser(tmp_path)
    monkeypatch.setattr(F, "GREP_PER_FILE_LIMIT", 2)
    r = b.search_text("needle")
    assert r.truncated is True
    assert len([h for h in r.hits if h.path == "a.txt"]) == 2
    assert len([h for h in r.hits if h.path == "b.txt"]) == 2  # 上限对每个文件生效
    monkeypatch.setattr(F, "GREP_PER_FILE_LIMIT", 20)
    monkeypatch.setattr(F, "GREP_TOTAL_LIMIT", 4)
    r2 = b.search_text("needle")
    assert r2.truncated is True
    assert len(r2.hits) == 4


def test_grep_line_truncated_and_utf8(tree):
    """超长行截断;UTF-8 中文正常命中。"""
    (tree / "long.txt").write_text("x" * 300 + " needle" + "y" * 300, encoding="utf-8")
    (tree / "cn.md").write_text("中文行包含 needle\n", encoding="utf-8")
    r = SafeFileBrowser(tree).search_text("needle")
    long_hit = next(h for h in r.hits if h.path == "long.txt")
    assert len(long_hit.text) == 200
    cn = next(h for h in r.hits if h.path == "cn.md")
    assert cn.text == "中文行包含 needle"


def test_names_walk_no_follow_symlink(tmp_path):
    """symlink 出根的目录不被跟随(walk followlinks=False)。"""
    outside = tmp_path.parent / "ogw-outside-search"
    outside.mkdir(exist_ok=True)
    try:
        (outside / "leak.txt").write_text("", encoding="utf-8")
        (tmp_path / "link").symlink_to(outside)
        r = SafeFileBrowser(tmp_path).search_names("leak")
        assert r.items == ()
        # symlink 自身作为条目会出现(walk 列出它),但不会进去
        r2 = SafeFileBrowser(tmp_path).search_names("link")
        assert [i.path for i in r2.items] == ["link"]
    finally:
        import shutil

        shutil.rmtree(outside, ignore_errors=True)
