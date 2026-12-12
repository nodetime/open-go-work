"""rewind 服务:四步时序的编排(busy 拒/停笔/截三件)。

注:brief 原稿把转录写在 tmp_path 根下,与 transcript_path 的
~/.claude/projects/<key>/ 定位对不上;这里用 HOME 指到 tmp_path 修正,
服务定位逻辑以实现为准(转录是唯一真相)。"""
import asyncio
import importlib
import json

import pytest

from application.rewind_service import RewindError, rewind_session
from infrastructure import transcript as transcript_mod
from infrastructure.transcript import count_user_turns, transcript_path


@pytest.fixture(autouse=True)
def _fake_home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))  # transcript_path 落进 tmp_path


class FakeRunner:
    def __init__(self):
        self.busy, self.closed = False, []

    def is_busy(self, sid):
        return self.busy

    async def close_session(self, sid):
        self.closed.append(sid)


class FakeStore:
    def __init__(self, max_turn):
        self._max = max_turn

    def max_turn_no(self, sid):
        return self._max

    def trim_from(self, sid, n):
        self.trimmed = n
        return 2

    def append(self, sid, turn_no, *, kind, **kw):
        self.mark = (turn_no, kind)


def _mk_transcript(tmp_path, sid, users=3):
    lines = []
    for i in range(users):
        lines.append({"type": "user", "message": {"content": f"m{i+1}"}})
        lines.append({"type": "assistant", "message": {"content": f"r{i+1}"}})
    p = transcript_path(tmp_path, sid)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(
        "\n".join(json.dumps(d, ensure_ascii=False) for d in lines) + "\n",
        encoding="utf-8",
    )
    return p


def test_回滚成功_四步齐发(tmp_path):
    sid = "s-1"
    p = _mk_transcript(tmp_path, sid)
    r, st = FakeRunner(), FakeStore(max_turn=3)
    msg = asyncio.run(rewind_session(r, st, tmp_path, sid, 7, 2, transcript=transcript_mod))
    assert r.closed == [sid]  # 停笔
    assert st.trimmed == 2  # 事件裁剪
    assert st.mark == (2, "rewind")  # 分隔事件
    assert count_user_turns(p) == 1  # 转录剩第1条
    assert "2" in msg


def test_expect文本锚定_匹配才截断(tmp_path):
    """expect_text(composed)前 24 字落在转录第 n 行原文内 → 正常截断。"""
    sid = "s-4"
    raw = "帮我把这份市场调研报告重新梳理一版,重点突出竞品对比与定价策略"
    lines = [
        {"type": "user", "message": {"content": "先看看目录"}},
        {"type": "assistant", "message": {"content": "好的"}},
        {"type": "user", "message": {"content": raw}},
        {"type": "assistant", "message": {"content": "收到"}},
    ]
    p = transcript_path(tmp_path, sid)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(
        "\n".join(json.dumps(d, ensure_ascii=False) for d in lines) + "\n",
        encoding="utf-8",
    )
    r, st = FakeRunner(), FakeStore(max_turn=2)
    msg = asyncio.run(rewind_session(
        r, st, tmp_path, sid, 7, 2,
        transcript=transcript_mod,
        # composed 形态:用户原文在前、附件附注在后,锚取前 24 字仍是纯原文
        expect_text=raw + "\n(用户发来附件,请先用 Read 工具查看:a.png。)",
    ))
    assert r.closed == [sid]
    assert st.trimmed == 2
    assert count_user_turns(p) == 1
    assert "2" in msg


def test_expect文本锚定_不匹配拒绝且转录原样(tmp_path):
    """失败轮错位:事件轮号指向的转录行不是那条消息 → 拒绝,文件一字不动。"""
    sid = "s-5"
    p = _mk_transcript(tmp_path, sid)
    r, st = FakeRunner(), FakeStore(max_turn=3)
    before = p.read_text(encoding="utf-8")
    with pytest.raises(RewindError, match="找不到"):
        asyncio.run(rewind_session(
            r, st, tmp_path, sid, 7, 2,
            transcript=transcript_mod, expect_text="一条转录里不存在的消息",
        ))
    assert r.closed == []  # 校验失败连停笔都不发生(只读检查在前)
    assert p.read_text(encoding="utf-8") == before  # 转录未被改动


def test_expect为空_不锚定_存量语义零变化(tmp_path):
    sid = "s-6"
    _mk_transcript(tmp_path, sid)
    r, st = FakeRunner(), FakeStore(max_turn=3)
    msg = asyncio.run(rewind_session(
        r, st, tmp_path, sid, 7, 2, transcript=transcript_mod,
    ))
    assert "2" in msg  # API 可编程直连路径(不带 expect)行为不变


def test_busy拒绝(tmp_path):
    sid = "s-2"
    _mk_transcript(tmp_path, sid)
    r, st = FakeRunner(), FakeStore(max_turn=3)
    r.busy = True
    with pytest.raises(RewindError, match="任务"):
        asyncio.run(rewind_session(r, st, tmp_path, sid, 7, 1, transcript=transcript_mod))


def test_nth_user_text_取第n行原文_越界空串(tmp_path):
    sid = "s-7"
    _mk_transcript(tmp_path, sid)
    p = transcript_path(tmp_path, sid)
    assert transcript_mod.nth_user_text(p, 2) == "m2"
    assert transcript_mod.nth_user_text(p, 9) == ""  # 越界返回空串
    assert transcript_mod.nth_user_text(p, 0) == ""


def test_轮号越界拒绝(tmp_path):
    sid = "s-3"
    _mk_transcript(tmp_path, sid)
    r, st = FakeRunner(), FakeStore(max_turn=3)
    with pytest.raises(RewindError, match="范围"):
        asyncio.run(rewind_session(r, st, tmp_path, sid, 7, 4, transcript=transcript_mod))


def test_文本定位_轮号错位也截对位置(tmp_path, monkeypatch):
    """真实事故形态:事件 6 轮 vs 转录 2 条人类行。传 n=6(越界)+ 文本锚,
    以文本定位到第 2 条截断——界面显示什么消息,就回滚到它之前。"""
    monkeypatch.setenv("HOME", str(tmp_path))
    sid = "s-anchor"
    p = _mk_transcript(tmp_path, sid)
    r, st = FakeRunner(), FakeStore(max_turn=6)
    transcript = importlib.import_module("infrastructure.transcript")
    msg = asyncio.run(rewind_session(
        r, st, tmp_path, sid, 7, 6, expect_text="m2", transcript=transcript))
    assert "第 2 条" in msg  # 定位到 2,不是轮号 6
    from infrastructure.transcript import count_user_turns
    assert count_user_turns(p) == 1  # 第 2 条之前 = 只剩第 1 条
    assert st.trimmed == 2


class FakeRemote:
    """远端回退的文件面替身:副本就是本地这份转录,截断按偏移作用到它上面。"""

    def __init__(self, path, *, changed=False):
        self.path, self.changed = path, changed
        self.pulls, self.cuts = 0, []

    async def sync_main(self):
        self.pulls += 1
        return self.path if self.path.exists() else None

    async def truncate(self, *, expected_size, length):
        self.cuts.append((expected_size, length))
        if self.changed:
            return False
        self.path.write_bytes(self.path.read_bytes()[:length] or b"\n")
        return True


def test_should_cut_on_the_owning_machine_when_the_project_is_remote(tmp_path):
    sid = "s-r1"
    p = _mk_transcript(tmp_path, sid)
    size = p.stat().st_size
    offset = transcript_mod.cut_offset_before_nth_user(p, 2)
    r, st, remote = FakeRunner(), FakeStore(max_turn=3), FakeRemote(p)
    asyncio.run(rewind_session(
        r, st, tmp_path, sid, 7, 2, transcript=transcript_mod, remote=remote))
    assert r.closed == [sid]
    assert remote.cuts == [(size, offset)]
    assert count_user_turns(p) == 1
    assert st.trimmed == 2


def test_should_refuse_and_keep_events_when_the_remote_transcript_changed(tmp_path):
    sid = "s-r2"
    p = _mk_transcript(tmp_path, sid)
    st, remote = FakeStore(max_turn=3), FakeRemote(p, changed=True)
    with pytest.raises(RewindError):
        asyncio.run(rewind_session(
            FakeRunner(), st, tmp_path, sid, 7, 2, transcript=transcript_mod, remote=remote))
    assert count_user_turns(p) == 3
    assert not hasattr(st, "trimmed")


def test_should_refuse_when_the_owning_machine_has_no_transcript(tmp_path):
    remote = FakeRemote(tmp_path / "missing.jsonl")
    with pytest.raises(RewindError):
        asyncio.run(rewind_session(
            FakeRunner(), FakeStore(max_turn=3), tmp_path, "s-r3", 7, 1,
            transcript=transcript_mod, remote=remote))
