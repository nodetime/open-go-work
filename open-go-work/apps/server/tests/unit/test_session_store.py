"""SessionStore:CRUD + 当前指针 + 首条补题 + 删除级联。内存 SQLite,零外部依赖。"""
import pytest
from sqlalchemy.orm import Session

from infrastructure.db import make_engine
from infrastructure.repositories import (
    Base,
    MessageRecordRow,
    ProjectRow,
    SqliteSessionStore,
    TurnEventRow,
)


@pytest.fixture()
def store():
    engine = make_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as s:  # 当前指针挂在 project.current_session_id 上,先种一条项目
        s.add(ProjectRow(sender="wxid_t", name="默认", cwd="/w/1", slug="t"))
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


def test_删除会话_流水轮事件级联清_指针置空(store):
    s = store.create(1, "待删")
    store.save_cc_session(s.id, "cc-x")
    store.set_current(1, s.id)
    keep = store.create(1, "保留")
    with Session(store._engine) as db:  # 裸列无 FK,种关联行验手写级联
        db.add(MessageRecordRow(direction="in", sender="wxid_t", text="hi", session_id=s.id))
        db.add(MessageRecordRow(direction="out", sender="wxid_t", text="ok", session_id=keep.id))
        db.add(TurnEventRow(session_id=s.id, turn_no=1, seq=1, kind="prompt"))
        db.add(TurnEventRow(session_id=keep.id, turn_no=1, seq=1, kind="prompt"))
        db.commit()

    assert store.delete(s.id) is True
    assert store.get(s.id) is None
    assert store.current_of(1) is None  # 指针指向被删线 → 置空(懒建容忍)
    with Session(store._engine) as db:
        assert db.query(MessageRecordRow).filter_by(session_id=s.id).count() == 0
        assert db.query(TurnEventRow).filter_by(session_id=s.id).count() == 0
        assert db.query(MessageRecordRow).filter_by(session_id=keep.id).count() == 1
        assert db.query(TurnEventRow).filter_by(session_id=keep.id).count() == 1


def test_删除不存在的会话返回False(store):
    assert store.delete(999) is False


def test_clear_all(store):
    store.create(1)
    store.clear_all()
    assert store.list_of(1) == []


def test_sid_origin_存量默认cc_平台派可标(store):
    """ADR-007 D6:会话 id 来源留痕——存量 'cc'(列默认),平台派生写 'platform'。"""
    s = store.ensure_current(1, "线")
    assert store.get(s.id).sid_origin == "cc"  # 建线默认:CC 自产语义
    store.save_cc_session(s.id, "sid-cc1")     # 老路径不带 origin:仍 cc
    assert store.get(s.id).sid_origin == "cc"
    store.save_cc_session(s.id, "sid-p1", origin="platform")
    got = store.get(s.id)
    assert got.sid_origin == "platform" and got.cc_session_id == "sid-p1"


def test_会话模式_落列与往返(store):
    """三模式:默认 NULL(=auto);set_permission_mode 往返;不存在会话 False。"""
    s = store.ensure_current(1, "三模式")
    assert s.permission_mode is None  # 新线默认跟随全局(auto)
    assert store.set_permission_mode(s.id, "plan") is True
    assert store.get(s.id).permission_mode == "plan"
    assert store.set_permission_mode(s.id, "bypass") is True
    assert store.get(s.id).permission_mode == "bypass"
    assert store.set_permission_mode(s.id, None) is True  # 清 = 回 auto
    assert store.get(s.id).permission_mode is None
    assert store.set_permission_mode(999, "plan") is False
