"""项目 store 集成测试(内存 SQLite)。"""
from infrastructure.db import make_engine
from infrastructure.repositories import SqliteProjectStore


def make_store(tmp_path) -> SqliteProjectStore:
    return SqliteProjectStore(
        make_engine("sqlite:///:memory:"), work_root=tmp_path / "work"
    )


def test_新用户默认项目落在work_root下(tmp_path):
    st = make_store(tmp_path)
    p = st.ensure_default("wxid_a")
    assert p.name == "默认"
    assert p.cwd == str(tmp_path / "work" / f"p{p.id}")  # 隔离工作区,不再落全局目录
    assert (tmp_path / "work" / f"p{p.id}").is_dir()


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

# 旧「项目单槽位会话」用例已随 ProjectStore.session_of/save_session/clear_sessions
# 移除(T3);会话语义由 tests/unit/test_session_store.py 全量承接。


def test_重装后旧节点的项目整体迁到新节点(tmp_path):
    """一键吊销并重装会换节点身份(新 node_id);项目的 cwd 在远端机器上原封不动,
    只需要把归属改到新节点,否则项目会挂在已吊销的节点上不可用。"""
    st = make_store(tmp_path)
    st.create("u", "p1", node_id=3, cwd="/srv/p1")
    st.create("u", "p2", node_id=3, cwd="/srv/p2")
    st.create("u", "other", node_id=9, cwd="/srv/other")
    assert st.reassign_node(3, 7) == 2
    owners = {p.name: p.node_id for p in st.list_all() if p.name in {"p1", "p2", "other"}}
    assert owners == {"p1": 7, "p2": 7, "other": 9}


def test_迁移归属时旧节点没有项目则返回0(tmp_path):
    assert make_store(tmp_path).reassign_node(3, 7) == 0
