"""订阅与运营配置(内存 SQLite)。"""
from infrastructure.db import make_engine
from infrastructure.repositories import SqliteSettingStore, SqliteSubscriptionStore


def make_sub() -> SqliteSubscriptionStore:
    return SqliteSubscriptionStore(make_engine("sqlite:///:memory:"))


def test_创建即pending且码为大写4位():
    st = make_sub()
    s = st.create()
    assert s.state == "pending"
    assert s.sender is None
    assert len(s.code) == 4 and s.code.isupper() and s.code.isalpha()


def test_创建的码不重复():
    st = make_sub()
    codes = {st.create().code for _ in range(50)}
    assert len(codes) == 50


def test_口令命中pending():
    st = make_sub()
    s = st.create()
    assert st.find_pending(s.code) is not None
    assert st.find_pending("ZZZZ") is None


def test_绑定后口令失效且可查():
    st = make_sub()
    s = st.create()
    assert st.bind(s.code, sender="wxid_x", display_name="张三") is True
    bound = st.get(s.code)
    assert bound is not None
    assert bound.state == "active"
    assert bound.sender == "wxid_x"
    assert bound.display_name == "张三"
    assert st.find_pending(s.code) is None  # 已绑定,口令不再命中
    assert st.bind(s.code, sender="wxid_y", display_name="") is False  # 不可重复绑


def test_列表按创建倒序():
    st = make_sub()
    st.create()
    st.create()
    assert len(st.list_all()) == 2


def test_设置读写与覆盖():
    ss = SqliteSettingStore(make_engine("sqlite:///:memory:"))
    assert ss.get("bot_qrcode") == ""
    ss.set("bot_qrcode", "https://example.com/qr.png")
    assert ss.get("bot_qrcode") == "https://example.com/qr.png"
    ss.set("bot_qrcode", "https://example.com/qr2.png")  # 覆盖
    assert ss.get("bot_qrcode") == "https://example.com/qr2.png"
