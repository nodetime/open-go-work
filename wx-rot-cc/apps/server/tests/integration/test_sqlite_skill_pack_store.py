"""技能包 store 集成测试(内存 SQLite)。"""
from infrastructure.db import make_engine
from infrastructure.repositories import SqliteSkillPackStore


def make_store() -> SqliteSkillPackStore:
    return SqliteSkillPackStore(make_engine("sqlite:///:memory:"))


def test_包目录upsert与列表():
    st = make_store()
    st.upsert_pack("copywriting", "文案包", alias="文案", keywords=("小红书", "标题"))
    st.upsert_pack("copywriting", "文案包Pro", alias="文案", keywords=("朋友圈",))
    packs = st.list_packs()
    assert len(packs) == 1  # 同名覆盖
    assert packs[0].title == "文案包Pro"
    assert packs[0].keywords == ("朋友圈",)


def test_开通与查询():
    st = make_store()
    st.upsert_pack("copywriting", "文案包", alias="文案", keywords=("小红书",))
    assert st.grant("wxid_a", "copywriting") is True
    assert st.grant("wxid_a", "copywriting") is False  # 重复开通幂等拒绝
    owned = st.packs_of("wxid_a")
    assert len(owned) == 1
    assert owned[0].name == "copywriting"
    assert owned[0].keywords == ("小红书",)
    assert owned[0].always_on is False
    assert st.packs_of("wxid_b") == []  # 未开通用户为空


def test_常驻标记与收回():
    st = make_store()
    st.upsert_pack("worker", "打工人包")
    st.grant("wxid_a", "worker", always_on=True)
    assert st.packs_of("wxid_a")[0].always_on is True
    assert st.revoke("wxid_a", "worker") is True
    assert st.packs_of("wxid_a") == []
    assert st.revoke("wxid_a", "worker") is False  # 收回不存在的记录


def test_删除包():
    st = make_store()
    st.upsert_pack("copywriting", "文案包")
    st.grant("wxid_a", "copywriting")
    assert st.delete_pack("copywriting") is True
    assert st.packs_of("wxid_a") == []  # 用户侧级联失效
    assert st.delete_pack("copywriting") is False
