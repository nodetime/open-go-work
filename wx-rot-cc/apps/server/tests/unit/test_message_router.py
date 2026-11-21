"""domain 单测:MessageRouter 词法解析(纯函数,零 IO)。

只做词法:斜杠命令、井号串、正文剥离。语义(井号是项目还是技能包)
由 application 层查库决定。
"""
from domain.message_router import MessageRouter

R = MessageRouter()


def test_普通消息原样():
    p = R.parse("帮我调研 X")
    assert p.slash is None and p.tags == ()
    assert p.prompt == "帮我调研 X"


def test_单个井号词与正文剥离():
    p = R.parse("#文案 帮我写标题")
    assert p.tags == ("文案",)
    assert p.prompt == "帮我写标题"


def test_多个井号词连续():
    p = R.parse("#店铺 #电商 写上架文案")
    assert p.tags == ("店铺", "电商")
    assert p.prompt == "写上架文案"


def test_井号后无正文():
    p = R.parse("#文案")
    assert p.tags == ("文案",)
    assert p.prompt == ""


def test_正文中间的井号不算指令():
    p = R.parse("标题里带 #话题 的正文")
    assert p.tags == ()
    assert p.prompt == "标题里带 #话题 的正文"


def test_切换命令():
    p = R.parse("/切换 小红书")
    assert p.slash == "switch" and p.slash_arg == "小红书"
    assert p.tags == () and p.prompt == ""


def test_列出项目命令():
    p = R.parse("/项目")
    assert p.slash == "list" and p.slash_arg == ""


def test_未知斜杠命令():
    p = R.parse("/foo bar")
    assert p.slash is None
    assert p.prompt == "/foo bar"  # 不识别则原样,交给 claude


def test_空白消息():
    p = R.parse("   ")
    assert p.slash is None and p.tags == ()
    assert p.prompt == ""


def test_井号词与切换混合_斜杠优先():
    p = R.parse("/切换 店铺")
    assert p.slash == "switch"
    assert p.tags == ()


def test_plan斜杠中英文都认():
    r = MessageRouter().parse("/plan 给登录加验证码")
    assert r.slash == "plan" and r.slash_arg == "给登录加验证码"
    r2 = MessageRouter().parse("/方案 修个bug")
    assert r2.slash == "plan" and r2.slash_arg == "修个bug"


def test_新会话命令():
    p = R.parse("/新会话")
    assert p.slash == "new_session" and p.slash_arg == ""


def test_会话命令():
    p = R.parse("/会话")
    assert p.slash == "sessions" and p.slash_arg == ""


def test_模型命令():
    p = R.parse("/模型")
    assert p.slash == "model" and p.slash_arg == ""


def test_会话带数字参数():
    p = R.parse("/会话 2")
    assert p.slash == "sessions" and p.slash_arg == "2"


def test_compact命令():
    p = R.parse("/compact")
    assert p.slash == "compact" and p.slash_arg == ""


def test_压缩不再是指令():
    # 中文名已废弃:用 CC 原生 /compact,「压缩」只留在描述文案里
    p = R.parse("/压缩")
    assert p.slash is None


def test_改名命令():
    p = R.parse("/改名 新名字")
    assert p.slash == "rename" and p.slash_arg == "新名字"


def test_改名英文别名():
    p = R.parse("/rename 新名字")
    assert p.slash == "rename"


def test_回滚命令():
    p = R.parse("/rewind 3")
    assert p.slash == "rewind" and p.slash_arg == "3"


def test_回滚中文别名():
    p = R.parse("/回滚 2")
    assert p.slash == "rewind" and p.slash_arg == "2"


def test_模式命令_中英双名与带参():
    p = R.parse("/模式")
    assert p.slash == "mode" and p.slash_arg == ""
    p = R.parse("/模式 2")
    assert p.slash == "mode" and p.slash_arg == "2"
    p = R.parse("/mode")
    assert p.slash == "mode"


def test_站点命令_无参即列表():
    p = R.parse("/站点")
    assert p.slash == "site" and p.slash_arg == ""
    assert p.tags == () and p.prompt == ""


def test_站点命令_带子命令参数():
    p = R.parse("/站点 发布 web . node index.js")
    assert p.slash == "site"
    assert p.slash_arg == "发布 web . node index.js"


def test_站点命令_引号命令原样保留():
    p = R.parse('/站点 发布 web . "node index.js" 4705')
    assert p.slash == "site"
    assert p.slash_arg == '发布 web . "node index.js" 4705'
