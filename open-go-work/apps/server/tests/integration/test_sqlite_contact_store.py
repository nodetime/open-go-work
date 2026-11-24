"""通讯录(备注)集成测试:内存 SQLite。"""
from infrastructure.db import make_engine
from infrastructure.repositories import SqliteContactStore


def make_store() -> SqliteContactStore:
    return SqliteContactStore(make_engine("sqlite:///:memory:"))


def test_无备注返回空串():
    st = make_store()
    assert st.get_name("wxid_x") == ""


def test_设置与更新备注():
    st = make_store()
    st.set_name("wxid_x", "张三")
    assert st.get_name("wxid_x") == "张三"
    st.set_name("wxid_x", "张三丰")  # 更新覆盖
    assert st.get_name("wxid_x") == "张三丰"


def test_列表按sender排序():
    st = make_store()
    st.set_name("wxid_b", "乙")
    st.set_name("wxid_a", "甲")
    assert [(c.sender, c.display_name) for c in st.list_all()] == [
        ("wxid_a", "甲"),
        ("wxid_b", "乙"),
    ]


def test_无token返回空串():
    st = make_store()
    assert st.get_token("wxid_x") == ""


def test_保存与刷新token():
    st = make_store()
    st.save_token("wxid_x", "tok-1")
    assert st.get_token("wxid_x") == "tok-1"
    st.save_token("wxid_x", "tok-2")  # 消息到达即刷新,覆盖旧值
    assert st.get_token("wxid_x") == "tok-2"


def test_存token不覆盖已有备注():
    st = make_store()
    st.set_name("wxid_x", "张三")
    st.save_token("wxid_x", "tok-1")
    assert st.get_name("wxid_x") == "张三"
    assert st.get_token("wxid_x") == "tok-1"
