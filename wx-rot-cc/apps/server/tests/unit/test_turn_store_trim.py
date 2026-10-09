"""turn_event 的轮次裁剪:rewind 的视图面。"""
import sqlalchemy as sa

from infrastructure.db import make_engine
from infrastructure.repositories import SqliteTurnEventStore


def _store(tmp_path):
    engine = make_engine(f"sqlite:///{tmp_path}/t.db")
    st = SqliteTurnEventStore(engine)
    for t in (1, 1, 2, 2, 3):
        st.append(9, t, kind="text", text="x")
    return st


def test_trim_from删到指定轮之前(tmp_path):
    st = _store(tmp_path)
    assert st.trim_from(9, 2) == 3  # 轮2×2 + 轮3×1 共 3 条
    assert st.trim_from(9, 99) == 0  # 再删无匹配


def test_trim_from无事件会话返回0(tmp_path):
    st = _store(tmp_path)
    assert st.trim_from(42, 1) == 0
