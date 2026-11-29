"""轮事件批量落账(P1-7):逐事件 fsync 在 CC 高速输出时碎化卡顿事件循环。

契约:prompt/result 即时落;中间事件缓冲,阈值(20)或终态刷;
seq 批内连续;崩溃丢尾部缓冲的代价已在批次三决策(D3)接受。
"""
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from infrastructure.repositories import SqliteTurnEventStore, TurnEventRow, _BoundRecorder


@pytest.fixture()
def recorder(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path/'t.db'}")
    store = SqliteTurnEventStore(engine)
    rec = _BoundRecorder(store, session_id=1)
    rec.begin()
    rec._engine = engine  # 便于读回
    return rec


def _rows(recorder):
    with Session(recorder._engine) as s:
        return [(r.seq, r.kind) for r in s.scalars(
            select(TurnEventRow).order_by(TurnEventRow.seq)).all()]


def test_prompt即时落_中间事件缓冲到阈值(recorder):
    recorder.append(kind="prompt", text="问")
    assert _rows(recorder) == [(1, "prompt")], "prompt 必须即时可见"

    for i in range(19):
        recorder.append(kind="tool_use", tool=f"t{i}")
    assert len(_rows(recorder)) == 1 + 0, "19 条未到阈值应仍在缓冲"

    recorder.append(kind="tool_use", tool="t19")
    rows = _rows(recorder)
    assert len(rows) == 21, "第 20 条触发批量落账"
    assert [r[0] for r in rows] == list(range(1, 22)), "seq 批内连续"


def test_result终态立即清盘(recorder):
    recorder.append(kind="prompt")
    recorder.append(kind="text", text="中间")
    recorder.append(kind="result", text="终")
    rows = _rows(recorder)
    assert [k for _, k in rows] == ["prompt", "text", "result"], "终态强制清盘"


def test_多轮seq跨轮递增不重号(recorder):
    recorder.append(kind="prompt")
    recorder.append(kind="result")
    recorder.begin()  # 第二轮:begin 先清上一轮残留
    recorder.append(kind="prompt")
    recorder.append(kind="result")
    seqs = [s for s, _ in _rows(recorder)]
    assert seqs == sorted(set(seqs)), "跨轮 seq 不得重号"


def test_start即时落_界面立刻从排队中翻成执行中(recorder):
    """start 是「排队中 → 执行中」的唯一依据:若跟着工具事件进缓冲,
    界面要多等一整批(最多 20 条事件)才翻状态,排队被当成执行中。"""
    recorder.append(kind="prompt", text="问")
    recorder.append(kind="start")
    assert [k for _, k in _rows(recorder)] == ["prompt", "start"], "start 必须即时可见"
    # 领域种类表要认它:events_of 构造 TurnEvent 时会校验 kind
    store = recorder._store
    assert [e.kind for e in store.events_of(1)] == ["prompt", "start"]
