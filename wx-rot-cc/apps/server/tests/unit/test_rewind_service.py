"""rewind 服务:四步时序的编排(busy 拒/停笔/截三件)。

注:brief 原稿把转录写在 tmp_path 根下,与 transcript_path 的
~/.claude/projects/<key>/ 定位对不上;这里用 HOME 指到 tmp_path 修正,
服务定位逻辑以实现为准(转录是唯一真相)。"""
import asyncio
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


def test_busy拒绝(tmp_path):
    sid = "s-2"
    _mk_transcript(tmp_path, sid)
    r, st = FakeRunner(), FakeStore(max_turn=3)
    r.busy = True
    with pytest.raises(RewindError, match="任务"):
        asyncio.run(rewind_session(r, st, tmp_path, sid, 7, 1, transcript=transcript_mod))


def test_轮号越界拒绝(tmp_path):
    sid = "s-3"
    _mk_transcript(tmp_path, sid)
    r, st = FakeRunner(), FakeStore(max_turn=3)
    with pytest.raises(RewindError, match="范围"):
        asyncio.run(rewind_session(r, st, tmp_path, sid, 7, 4, transcript=transcript_mod))
