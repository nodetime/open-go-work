"""usage 扫描入口(scan_usage)的行为契约。

2026-12-09 之前这里验的是 TTL 缓存:全量扫转录是 823ms 级重活,靠 60 秒时间窗挡住
重复扫描。核心改造后换成增量索引——不再有「TTL 内命中缓存」这回事,每次调用都
同步,但只读文件新增的字节(实测稳态 9ms)。

文件保留下来是因为它守的三个意图没变,只是换了机制来满足:
  ① 第二次调用不该重读文件        → 增量:没有新增内容就不解析任何行
  ② 文件追加后要能拿到新数据      → 按字节偏移续读
  ③ 目录不存在返回空 / 按根目录隔离 → 各根目录各自的索引库
本文件从「入口函数 scan_usage」这一层验这三条;读取器与索引库内部的细节在
test_transcript_index.py。
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

import infrastructure.usage as u
from infrastructure.transcript_index import UsageIndex


def _write_jsonl(root: Path, project_dir: str, session: str, lines: list[dict]) -> Path:
    d = root / project_dir
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{session}.jsonl"
    p.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
    return p


def _assistant(mid: str, input_tokens: int = 1) -> dict:
    return {"type": "assistant", "timestamp": "2026-10-17T00:00:00Z",
            "message": {"id": mid, "model": "claude-x",
                        "usage": {"input_tokens": input_tokens, "output_tokens": 2}}}


def _bump_mtime(p: Path, delta: float = 5.0) -> None:
    """mtime 精度可能粗于两次写入的间隔;显式拨动保证测试确定。"""
    st = p.stat()
    os.utime(p, (st.st_atime, st.st_mtime + delta))


@pytest.fixture()
def index(tmp_path: Path) -> UsageIndex:
    return u.open_usage_index(tmp_path / "transcript_index.db")


# ---------------------------------------------------------------- ① 不重读

def test_没有新增内容时第二次调用不解析任何行(tmp_path, index):
    _write_jsonl(tmp_path, "x-work-p1", "s1", [_assistant("m1")])
    r1 = u.scan_usage(tmp_path, index)
    parsed_after_first = index.reader.parsed_lines

    r2 = u.scan_usage(tmp_path, index)

    assert index.reader.parsed_lines == parsed_after_first, "无新增内容时不该解析任何行"
    assert [r.req_id for r in r1] == [r.req_id for r in r2] == ["m1"]
    assert r1[0].input_tokens == 1


def test_每次返回新列表_调用方改动不会污染下次结果(tmp_path, index):
    """旧实现的缓存要特意返回副本、防调用方改脏;新实现每次从库读新列表。

    记录本身是 frozen 的(字段改不了,这是第一道保证);能被改脏的是列表容器
    (append/排序/清空)——这里钉住的是:动上一次的返回值,不影响下一次。"""
    _write_jsonl(tmp_path, "x-work-p1", "s1", [_assistant("m1"), _assistant("m2")])
    r1 = u.scan_usage(tmp_path, index)
    r1.append("脏数据")  # type: ignore[arg-type]
    r1.clear()
    r2 = u.scan_usage(tmp_path, index)
    assert sorted(r.req_id for r in r2) == ["m1", "m2"]
    assert r2 is not r1


# ---------------------------------------------------------------- ② 追加

def test_文件追加后能拿到新数据(tmp_path, index):
    p = _write_jsonl(tmp_path, "x-work-p1", "s1", [_assistant("m1")])
    assert {r.req_id for r in u.scan_usage(tmp_path, index)} == {"m1"}

    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps(_assistant("m2")) + "\n")
    _bump_mtime(p)
    assert {r.req_id for r in u.scan_usage(tmp_path, index)} == {"m1", "m2"}


def test_同id追加终值取末行(tmp_path, index):
    """流式分片:同一 message.id 先出一行部分用量,终值在后面。"""
    p = _write_jsonl(tmp_path, "x-work-p1", "s1", [_assistant("m1", input_tokens=1)])
    u.scan_usage(tmp_path, index)
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps(_assistant("m1", input_tokens=77)) + "\n")
    _bump_mtime(p)
    recs = [r for r in u.scan_usage(tmp_path, index) if r.req_id == "m1"]
    assert len(recs) == 1 and recs[0].input_tokens == 77


# ---------------------------------------------------------------- ③ 边界

def test_目录不存在返回空(tmp_path, index):
    assert u.scan_usage(tmp_path / "nope", index) == []


def test_不同根目录各有自己的索引互不串(tmp_path):
    """两个根目录各用一个索引库:各自只看到自己的文件。"""
    _write_jsonl(tmp_path / "a", "x-work-p1", "s1", [_assistant("m1")])
    _write_jsonl(tmp_path / "b", "y-work-p2", "s2", [_assistant("m2")])
    ra = u.scan_usage(tmp_path / "a", u.open_usage_index(tmp_path / "a.db"))
    rb = u.scan_usage(tmp_path / "b", u.open_usage_index(tmp_path / "b.db"))
    assert [r.session_id for r in ra] == ["s1"]
    assert [r.session_id for r in rb] == ["s2"]


def test_非工作目录与其他项目不误扫(tmp_path, index):
    _write_jsonl(tmp_path, "unrelated", "s0", [_assistant("nope")])
    _write_jsonl(tmp_path, "ok-work-p3", "s3", [_assistant("yep")])
    assert [r.req_id for r in u.scan_usage(tmp_path, index)] == ["yep"]


def test_索引库是派生数据_删掉后重建结果一致(tmp_path, index):
    """恢复手段:db 坏了就删。必须真的能用。"""
    _write_jsonl(tmp_path, "x-work-p1", "s1", [_assistant("m1"), _assistant("m2")])
    before = sorted(r.req_id for r in u.scan_usage(tmp_path, index))
    index.db_path.unlink()
    after = sorted(r.req_id for r in u.scan_usage(tmp_path, u.open_usage_index(index.db_path)))
    assert before == after == ["m1", "m2"]
