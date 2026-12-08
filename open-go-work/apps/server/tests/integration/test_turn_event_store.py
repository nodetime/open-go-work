"""turn_event 仓储(ADR-001 刀一):seq 原子分配 / 外键回填 / 分页 / 绑定记录器。"""

from infrastructure.db import make_engine
from infrastructure.repositories import SqliteTurnEventStore


def make_store() -> SqliteTurnEventStore:
    return SqliteTurnEventStore(make_engine("sqlite:///:memory:"))


def test_seq自动递增_跨轮连续():
    st = make_store()
    st.append(1, 1, kind="text", text="a", payload="{}")
    st.append(1, 1, kind="tool_use", tool="Read", text="b.py", payload="{}")
    st.append(1, 2, kind="text", text="第二轮", payload="{}")
    evs = st.events_of(1)
    assert [e.seq for e in evs] == [1, 2, 3]
    assert [e.turn_no for e in evs] == [1, 1, 2]


def test_绑定记录器_begin后自动带上下文():
    st = make_store()
    rec = st.recorder_for(7)
    assert rec.begin() == 1
    rec.append(kind="text", text="hi", payload="{}")
    rec.append(kind="tool_use", tool="Bash", text="pytest", payload="{}")
    rec.flush()  # P1-7 新契约:工具类批量缓冲,断言前显式清盘
    evs = st.events_of(7)
    assert len(evs) == 2 and all(e.session_id == 7 and e.turn_no == 1 for e in evs)


def test_begin失败安全_不炸主流程_整轮不落账(monkeypatch):
    """开不了轮就整轮放弃:与 append/bind_outbound 的失败安全契约一致。"""
    st = make_store()
    rec = st.recorder_for(7)

    def boom(session_id: int) -> int:
        raise RuntimeError("database is locked")

    monkeypatch.setattr(st, "begin_turn", boom)
    assert rec.begin() == 0  # 失败归零,不抛
    rec.append(kind="text", text="hi", payload="{}")  # _turn=0:静默跳过
    rec.bind_outbound(42)
    assert st.events_of(7) == []


def test_外键回填_该轮全挂outbound():
    st = make_store()
    rec = st.recorder_for(7)
    rec.begin()
    rec.append(kind="text", text="a", payload="{}")
    rec.append(kind="tool_result", text="ok", payload="{}")
    rec.bind_outbound(42)
    evs = st.events_of(7)
    assert all(e.outbound_id == 42 for e in evs)


def test_回填只影响当轮_下一轮不沾():
    st = make_store()
    r1 = st.recorder_for(7)
    r1.begin()
    r1.append(kind="text", text="t1", payload="{}")
    r1.bind_outbound(10)
    r2 = st.recorder_for(7)
    assert r2.begin() == 2  # 轮号递增
    r2.append(kind="text", text="t2", payload="{}")
    by_turn = {e.turn_no: e for e in st.events_of(7)}
    assert by_turn[1].outbound_id == 10 and by_turn[2].outbound_id is None


def test_before_seq倒序分页():
    st = make_store()
    for i in range(5):
        st.append(1, 1, kind="text", text=f"e{i}", payload="{}")
    page1 = st.events_of(1, limit=3)          # 最新页:3,4,5
    page2 = st.events_of(1, before_seq=page1[0].seq, limit=3)  # 0,1,2
    assert [e.seq for e in page1] == [3, 4, 5]
    assert [e.seq for e in page2] == [1, 2]


def test_events_before按种类取窗口之前的锚点():
    """/turns 窗口切在跑的轮中间时靠它取回 prompt/start:只认指定种类、
    轮号不低于起点轮、seq 在窗口之前、且只在本会话;seq 升序。"""
    st = make_store()
    st.append(1, 1, kind="prompt", text="问1", payload="{}")      # seq 1
    st.append(1, 1, kind="start", payload="{}")                    # seq 2
    st.append(1, 1, kind="tool_use", tool="Read", payload="{}")    # seq 3
    st.append(1, 2, kind="prompt", text="问2", payload="{}")       # seq 4
    st.append(1, 2, kind="tool_use", tool="Read", payload="{}")    # seq 5
    st.append(2, 1, kind="prompt", text="别的会话", payload="{}")  # 会话 2 自己的 seq 1
    got = st.events_before(1, 5, from_turn_no=1, kinds=("prompt", "start"))
    assert [(e.seq, e.kind, e.text) for e in got] == [
        (1, "prompt", "问1"), (2, "start", ""), (4, "prompt", "问2")]
    got = st.events_before(1, 5, from_turn_no=2, kinds=("prompt", "start"))
    assert [(e.seq, e.kind) for e in got] == [(4, "prompt")]  # 轮号下限生效
    assert st.events_before(1, 1, from_turn_no=1, kinds=("prompt",)) == []  # 窗口最前


def test_记录器落账失败不炸主流程():
    st = make_store()
    bad = st.recorder_for(9)
    bad.begin()
    bad._store = None  # 破坏内部依赖,模拟库故障
    bad.append(kind="text", text="x", payload="{}")  # 不得抛
    bad.bind_outbound(1)  # 不得抛


def test_should_return_only_requested_turn_when_events_of_turn():
    """每轮更改的 diff 接口按轮取事件:只要这一轮、这个会话,seq 升序。"""
    st = make_store()
    st.append(1, 1, kind="prompt", text="一", payload="{}")
    st.append(1, 2, kind="prompt", text="二", payload="{}")
    st.append(2, 2, kind="prompt", text="别的会话", payload="{}")
    st.append(1, 2, kind="text", text="答二", payload="{}")
    got = [(e.kind, e.text) for e in st.events_of_turn(1, 2)]
    assert got == [("prompt", "二"), ("text", "答二")]
