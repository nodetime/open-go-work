"""SessionStore:CRUD + 当前指针 + 首条补题。内存 SQLite,零外部依赖。"""
import pytest
from sqlalchemy.orm import Session

from infrastructure.db import make_engine
from infrastructure.repositories import Base, ProjectRow, SqliteSessionStore


@pytest.fixture()
def store():
    engine = make_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as s:  # 当前指针挂在 project.current_session_id 上,先种一条项目
        s.add(ProjectRow(sender="wxid_t", name="默认", cwd="/w/1"))
        s.commit()
    return SqliteSessionStore(engine)


def test_建会话与指针(store):
    s = store.create(1, "调研")
    assert store.set_current(1, s.id) is True
    assert store.current_of(1).id == s.id


def test_ensure_current_无指针自动建线(store):
    s = store.ensure_current(1, "帮我看看登录bug")
    assert store.current_of(1).id == s.id
    assert s.cc_session_id is None


def test_指针指向别的项目会话_拒绝(store):
    s = store.create(1)
    assert store.set_current(2, s.id) is False


def test_save_cc_session_首条补题_已有题不覆盖(store):
    s = store.ensure_current(1)
    store.save_cc_session(s.id, "sid-1", title_hint="一个很长很长很长的首条消息超过二十个字符")
    got = store.get(s.id)
    assert got.cc_session_id == "sid-1"
    assert got.title == "一个很长很长很长的首条消息超过二十个字符"[:20]
    store.save_cc_session(s.id, "sid-2", title_hint="另一条")  # 有题不覆盖
    assert store.get(s.id).title != "另一条"


def test_改名与会话模型(store):
    s = store.create(1, "旧题")
    assert store.rename(s.id, "新题") is True
    assert store.set_model(s.id, "glm-5.3-flash") is True
    assert store.get(s.id).model_alias == "glm-5.3-flash"
    store.set_model(s.id, None)  # 清除 = 跟随默认
    assert store.get(s.id).model_alias is None


def test_列表按时间倒序限量(store):
    for i in range(5):
        store.create(1, f"s{i}")
    got = store.list_of(1, limit=3)
    assert len(got) == 3 and [s.title for s in got] == ["s4", "s3", "s2"]


def test_clear_all(store):
    store.create(1)
    store.clear_all()
    assert store.list_of(1) == []
