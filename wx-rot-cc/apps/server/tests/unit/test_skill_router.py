"""domain 单测:SkillRouter 技能选择规则(纯函数,零 IO)。"""
from domain.skill_router import SkillPack, SkillRouter


def pack(name: str, *, alias="", keywords=(), always_on=False) -> SkillPack:
    return SkillPack(
        name=name, title=name, alias=alias, keywords=tuple(keywords), always_on=always_on
    )


def test_井号按唤醒词点名包():
    r = SkillRouter()
    sel = r.select("#文案 帮我写保温杯标题", [pack("copywriting", alias="文案")])
    assert sel.packs == ("copywriting",)
    assert sel.prompt == "帮我写保温杯标题"  # 井号指令剥离,不进 prompt


def test_井号按包名点名同样生效():
    r = SkillRouter()
    sel = r.select("#copywriting 写标题", [pack("copywriting", alias="文案")])
    assert sel.packs == ("copywriting",)
    assert sel.prompt == "写标题"


def test_井号点名未开通的包_忽略且不影响正文():
    r = SkillRouter()
    sel = r.select("#文案 帮我写标题", [])  # 什么包都没买
    assert sel.packs == ()
    assert sel.prompt == "#文案 帮我写标题"  # 未命中指令按普通文本原样(井号保留)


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
    assert sel.packs == ("copywriting", "worker")  # 常驻+命中,排序去重


def test_结果按包名排序稳定():
    r = SkillRouter()
    owned = [pack("zeta", keywords=("a",)), pack("alpha", keywords=("a",))]
    sel = r.select("含 a 的消息", owned)
    assert sel.packs == ("alpha", "zeta")
