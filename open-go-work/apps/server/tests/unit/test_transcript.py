"""转录截断:定位/计数/备份/重写——rewind 的核心纯函数。"""
import json
from pathlib import Path

from infrastructure.transcript import (
    count_user_turns,
    cut_offset_before_nth_user,
    transcript_path,
    truncate_before_nth_user,
)


def _line(d: dict) -> str:
    return json.dumps(d, ensure_ascii=False)


def _mk(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)  # tmp_path 已存在,需 exist_ok
    lines = [
        {"type": "user", "message": {"content": "第一条"}},
        {"type": "assistant", "message": {"content": "回复1"}},
        {"type": "user", "message": {"content": [{"type": "tool_result"}]}},  # 工具结果,不算
        {"type": "assistant", "message": {"content": [{"type": "tool_use"}]}},
        {"type": "user", "isSidechain": True, "message": {"content": "侧链"}},  # 侧链,不算
        {"type": "user", "message": {"content": "第二条"}},
        {"type": "assistant", "message": {"content": "回复2"}},
        {"type": "user", "message": {"content": "第三条"}},
        {"type": "assistant", "message": {"content": "回复3"}},
    ]
    path.write_text("\n".join(_line(d) for d in lines) + "\n", encoding="utf-8")


def test_计数只认真人类消息(tmp_path):
    f = tmp_path / "t.jsonl"
    _mk(f)
    assert count_user_turns(f) == 3


def test_截断到第二条之前_备份存在(tmp_path):
    f = tmp_path / "t.jsonl"
    _mk(f)
    kept = truncate_before_nth_user(f, 2)
    rows = [json.loads(ln) for ln in f.read_text(encoding="utf-8").splitlines()]
    assert kept == len(rows) == 5  # 原样截断:第二条前的全部行(含工具行/侧链行)
    assert rows[0]["message"]["content"] == "第一条"
    assert isinstance(rows[2]["message"]["content"], list)  # 工具结果行原样保留
    assert rows[4]["isSidechain"] is True  # 侧链行原样保留
    baks = list(tmp_path.glob("t.rewind-*.bak"))
    assert len(baks) == 1
    bak_rows = [json.loads(ln) for ln in baks[0].read_text(encoding="utf-8").splitlines()]
    assert bak_rows[5]["message"]["content"] == "第二条"  # 备份是原文件


def test_转录路径转义(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    p = transcript_path(Path("/home/admin/x/work/p1"), "sid-1")
    assert p == tmp_path / ".claude/projects/-home-admin-x-work-p1/sid-1.jsonl"


def test_按文本定位真人类行(tmp_path):
    """anchor 定位:去空白前24字子串匹配,取最后一个匹配(用户重发同文回滚最近那条)。"""
    f = tmp_path / "t.jsonl"
    _mk(f)  # 三条:第一条/第二条/第三条
    from infrastructure.transcript import find_user_by_text
    assert find_user_by_text(f, "第二条") == 2
    assert find_user_by_text(f, "第 一 条") == 1  # 空白不敏感
    assert find_user_by_text(f, "不存在") == 0
    # 重发同文:取最后一条
    f.write_text(
        f.read_text(encoding="utf-8")
        + _line({"type": "user", "message": {"content": "第二条"}}) + "\n",
        encoding="utf-8")
    assert find_user_by_text(f, "第二条") == 4


def test_should_match_local_truncation_when_computing_the_cut_offset(tmp_path):
    """远端回退只下发偏移:偏移处截断的结果必须与本地 truncate_before_nth_user 逐字节相同。"""
    for n in (1, 2, 3, 4):
        src = tmp_path / f"src{n}.jsonl"
        _mk(src)
        raw = src.read_bytes()
        offset = cut_offset_before_nth_user(src, n)
        truncate_before_nth_user(src, n)
        expected = src.read_bytes()
        assert (raw[:offset] or b"\n") == expected


def test_should_keep_both_originals_when_two_rewinds_land_in_the_same_second(tmp_path):
    f = tmp_path / "t.jsonl"
    _mk(f)
    first = f.read_bytes()
    truncate_before_nth_user(f, 3)
    second = f.read_bytes()
    truncate_before_nth_user(f, 2)
    originals = sorted(b.read_bytes() for b in tmp_path.glob("t.rewind-*.bak"))
    assert originals == sorted([first, second])


def test_should_keep_the_newest_three_backups_by_time_when_names_mix_second_and_ms(tmp_path):
    f = tmp_path / "t.jsonl"
    _mk(f)
    for stamp in ("1799999999", "1765500000", "1765500001"):  # 旧版按秒命名的备份
        (tmp_path / f"t.rewind-{stamp}.bak").write_bytes(b"old")
    truncate_before_nth_user(f, 2)
    names = sorted(b.name for b in tmp_path.glob("t.rewind-*.bak"))
    assert len(names) == 3
    assert "t.rewind-1765500000.bak" not in names  # 数值上最旧的被淘汰
