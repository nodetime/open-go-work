"""项目 store 集成测试(内存 SQLite)。"""
from infrastructure.db import make_engine
from infrastructure.repositories import SqliteProjectStore


def make_store(tmp_path) -> SqliteProjectStore:
    return SqliteProjectStore(
        make_engine("sqlite:///:memory:"), default_cwd="/legacy", work_root=tmp_path / "work"
    )


def test_新用户自动建默认项目_沿用全局工作区(tmp_path):
    st = make_store(tmp_path)
    p = st.ensure_default("wxid_a")
    assert p.name == "默认" and p.cwd == "/legacy"
    assert st.projects_of("wxid_a")[0].id == p.id


def test_默认项目幂等_重复调用不重建(tmp_path):
    st = make_store(tmp_path)
    p1 = st.ensure_default("wxid_a")
    p2 = st.ensure_default("wxid_a")
    assert p1.id == p2.id
    assert len(st.projects_of("wxid_a")) == 1


def test_创建项目_工作区落在work_root下并建目录(tmp_path):
    st = make_store(tmp_path)
    p = st.create("wxid_a", "店铺")
    assert p.cwd == str(tmp_path / "work" / f"p{p.id}")
    assert (tmp_path / "work" / f"p{p.id}").is_dir()


def test_按名查找与当前指针(tmp_path):
    st = make_store(tmp_path)
    st.ensure_default("wxid_a")
    shop = st.create("wxid_a", "店铺")
    assert st.find_by_name("wxid_a", "店铺").id == shop.id
    assert st.find_by_name("wxid_a", "不存在") is None
    assert st.set_current("wxid_a", shop.id) is True
    assert st.ensure_default("wxid_a").id == shop.id  # 切换后当前即店铺
    assert st.set_current("wxid_a", 999) is False  # 不存在的项目


def test_项目会话独立存取与清空(tmp_path):
    st = make_store(tmp_path)
    st.ensure_default("wxid_a")
    p2 = st.create("wxid_a", "店铺")
    st.save_session(p2.id, "sess-shop")
    assert st.session_of(p2.id) == "sess-shop"
    assert st.session_of(1) is None  # 项目间隔离
    st.save_session(p2.id, "sess-shop-2")  # 覆盖
    st.clear_sessions()
    assert st.session_of(p2.id) is None
