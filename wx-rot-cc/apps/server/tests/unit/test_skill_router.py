"""domain 单测:SkillRouter 技能选择(纯函数,词法已由 MessageRouter 完成)。"""
from domain.skill_router import SkillPack, SkillRouter


def pack(name: str, *, alias="", keywords=(), always_on=False) -> SkillPack:
    return SkillPack(
        name=name, title=name, alias=alias, keywords=tuple(keywords), always_on=always_on
    )


def test_tags点名按唤醒词():
    r = SkillRouter()
    sel = r.select("帮我写保温杯标题", [pack("copywriting", alias="文案")], tags=("文案",))
    assert sel.packs == ("copywriting",)
    assert sel.prompt == "帮我写保温杯标题"  # 词法层已剥离井号


def test_tags点名按包名():
    r = SkillRouter()
    sel = r.select("写标题", [pack("copywriting", alias="文案")], tags=("copywriting",))
    assert sel.packs == ("copywriting",)


def test_未命中的tags丢弃():
    r = SkillRouter()
    sel = r.select("写标题", [pack("copywriting")], tags=("别的包",))
    assert sel.packs == ()
    assert sel.prompt == "写标题"


def test_关键词命中():
    r = SkillRouter()
    owned = [pack("copywriting", keywords=("小红书", "标题"))]
    sel = r.select("帮我写个小红书标题", owned)
    assert sel.packs == ("copywriting",)


def test_关键词未命中不选():
    r = SkillRouter()
    owned = [pack("copywriting", keywords=("小红书",))]
    sel = r.select("今天天气怎么样", owned)
    assert sel.packs == ()


def test_常驻包无条件带上并去重():
    r = SkillRouter()
    owned = [
        pack("copywriting", keywords=("小红书",), always_on=True),
        pack("worker", keywords=("周报",), always_on=True),
    ]
    sel = r.select("帮我写个小红书标题", owned)
    assert sel.packs == ("copywriting", "worker")


def test_结果按包名排序稳定():
    r = SkillRouter()
    owned = [pack("zeta", keywords=("a",)), pack("alpha", keywords=("a",))]
    sel = r.select("含 a 的消息", owned)
    assert sel.packs == ("alpha", "zeta")
