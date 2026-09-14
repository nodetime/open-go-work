"""会话存储集成测试:内存 SQLite,验证接续读写与清空。"""
from infrastructure.db import make_engine
from infrastructure.repositories import SqliteConversationStore


def make_store() -> SqliteConversationStore:
    return SqliteConversationStore(make_engine("sqlite:///:memory:"))


def test_保存与读取_滚动更新():
    st = make_store()
    assert st.get_session("wxid_a") is None  # 首次无会话
    st.save_session("wxid_a", "sess-1")
    assert st.get_session("wxid_a") == "sess-1"
    st.save_session("wxid_a", "sess-2")  # 第二轮滚动覆盖
    assert st.get_session("wxid_a") == "sess-2"


def test_sender隔离():
    st = make_store()
    st.save_session("wxid_a", "sess-a")
    st.save_session("wxid_b", "sess-b")
    assert st.get_session("wxid_a") == "sess-a"
    assert st.get_session("wxid_b") == "sess-b"


def test_清空_全部与单个():
    st = make_store()
    st.save_session("wxid_a", "s1")
    st.save_session("wxid_b", "s2")
    st.clear("wxid_a")  # 单个
    assert st.get_session("wxid_a") is None and st.get_session("wxid_b") == "s2"
    st.clear()  # 全部(换绑场景)
    assert st.get_session("wxid_b") is None
