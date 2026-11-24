"""单测:Bridge._on_message 把 SDK 消息适配为领域值对象(文本/语音/图片/文件)。

语音走微信自带转写文本(SDK 的 .text 对 VOICE 返回 ASR 文本);
图片/文件经 SDK 下载解密后落到 upload_root,路径随消息作为附件传递。
"""
import asyncio
from types import SimpleNamespace

from config import Settings
from infrastructure.ilink_bridge import Bridge


def make_bridge(tmp_path=None) -> Bridge:
    s = Settings()
    if tmp_path is not None:
        s = s.model_copy(update={"upload_root": tmp_path / "up"})
    return Bridge(s, asyncio.get_running_loop())


def sdk_msg(**kw) -> SimpleNamespace:
    base = dict(
        is_text=True,
        is_voice=False,
        is_image=False,
        is_file=False,
        is_video=False,
        text="你好",
        from_user="wxid_a",
        context_token="tok-1",
        raw_message={},
        file_name="",
        save=None,
    )
    base.update(kw)
    return SimpleNamespace(**base)


async def test_文本消息正常放行():
    b = make_bridge()
    b._on_message(sdk_msg(text="帮我调研 X"))
    await asyncio.sleep(0)
    assert b.queue.qsize() == 1
    msg = b.queue.get_nowait()
    assert msg.text == "帮我调研 X"
    assert msg.is_voice is False
    assert msg.attachments == ()


async def test_语音消息用微信转写文本进入队列():
    b = make_bridge()
    b._on_message(sdk_msg(is_text=False, is_voice=True, text="明天天气怎么样"))
    await asyncio.sleep(0)
    assert b.queue.qsize() == 1
    msg = b.queue.get_nowait()
    assert msg.text == "明天天气怎么样"
    assert msg.is_voice is True


async def test_无转写语音被忽略():
    b = make_bridge()
    b._on_message(sdk_msg(is_text=False, is_voice=True, text=None))
    await asyncio.sleep(0)
    assert b.queue.qsize() == 0


async def test_视频等不支持类型被忽略():
    b = make_bridge()
    b._on_message(sdk_msg(is_text=False, is_video=True, text=None))
    await asyncio.sleep(0)
    assert b.queue.qsize() == 0


async def test_图片消息下载为附件且带默认文案(tmp_path):
    saved_to = {}

    def fake_save(path):
        from pathlib import Path

        p = Path(str(path))
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"\x89PNG" + b"DATA")  # 带 PNG 魔数,触发扩展名嗅探
        saved_to["path"] = str(p)
        return p

    b = make_bridge(tmp_path)
    b._on_message(
        sdk_msg(is_text=False, is_image=True, text=None, file_name="shot.jpg", save=fake_save)
    )
    await asyncio.sleep(0)
    assert b.queue.qsize() == 1
    msg = b.queue.get_nowait()
    assert msg.attachments and msg.attachments[0].startswith(str(tmp_path))
    assert "图片" in msg.text  # 无文字时给 CC 的默认引导文案
    assert msg.attachments[0].endswith(".png")  # PNG 魔数嗅探修正了 .jpg 扩展名


async def test_文件消息带原始文件名(tmp_path):
    def fake_save(path):
        from pathlib import Path

        p = Path(str(path))
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"PDFDATA")
        return p

    b = make_bridge(tmp_path)
    b._on_message(
        sdk_msg(is_text=False, is_file=True, text=None, file_name="合同.pdf", save=fake_save)
    )
    await asyncio.sleep(0)
    msg = b.queue.get_nowait()
    assert msg.attachments and msg.attachments[0].endswith("合同.pdf")
    assert "文件" in msg.text


async def test_附件下载失败不炸且不影响后续消息(tmp_path):
    def bad_save(path):
        raise RuntimeError("CDN 超时")

    b = make_bridge(tmp_path)
    b._on_message(sdk_msg(is_text=False, is_image=True, text=None, saved=bad_save))
    await asyncio.sleep(0)
    assert b.queue.qsize() == 0  # 失败即丢弃
    b._on_message(sdk_msg(text="下一条正常"))
    await asyncio.sleep(0)
    assert b.queue.qsize() == 1


# ---------------------------------------------------------------- linkable_markdown
from infrastructure.ilink_bridge import linkable_markdown  # noqa: E402  # 分段用例:导入随用例分组


def test_代码块包裹的纯链接被拆开成可点链接():
    text = "拿去:\n```\nhttps://github.com/nodetime/sp-skills\n```"
    assert linkable_markdown(text) == "拿去:\n[https://github.com/nodetime/sp-skills](https://github.com/nodetime/sp-skills)"


def test_代码块多条链接逐条拆开():
    text = "```\nhttps://a.example/x\nhttps://b.example/y\n```"
    assert linkable_markdown(text) == (
        "[https://a.example/x](https://a.example/x)\n[https://b.example/y](https://b.example/y)")


def test_真正的代码块不动():
    code = "```python\nimport os\nprint(os.getcwd())\n```"
    assert linkable_markdown(code) == code


def test_独立一行裸链接转可点():
    text = "见下面:\nhttps://nodetimetop.oss-cn-hongkong.aliyuncs.com/share/20261017/chicken-demo\n完毕"
    assert linkable_markdown(text) == (
        "见下面:\n[https://nodetimetop.oss-cn-hongkong.aliyuncs.com/share/20261017/chicken-demo]"
        "(https://nodetimetop.oss-cn-hongkong.aliyuncs.com/share/20261017/chicken-demo)\n完毕")


def test_句中链接与已有链接语法不动():
    text = "详见 https://a.example/x 文档\n[打开](https://b.example/y)"
    assert linkable_markdown(text) == text


def test_非ASCII链接不动保持可复制():
    text = "https://nodetimetop.oss-cn-hongkong.aliyuncs.com/share/20261017/烤鸡指南"
    assert linkable_markdown(text) == text


def test_未闭合栅栏内的裸链接不加方括号_避免字面链接语法():
    text = "```text\n文件树\nhttps://a.example/x\n---\n📝 全文见:\nhttps://b.example/y"
    assert linkable_markdown(text) == text  # 栅栏内一律原样


# ---------------------------------------------------------------- P1-3 管道单点
from types import SimpleNamespace  # noqa: E402  # 分段用例:导入随用例分组


class _ExplodingContacts:
    """save_token 抛错(模拟 database is locked),get_name 也炸。"""

    def save_token(self, sender, token):
        raise OSError("database is locked")

    def get_name(self, sender):
        raise OSError("database is locked")


async def test_落库异常只丢token_消息照常入队(tmp_path):
    """P1-3:旁路写库失败没资格杀死入站管道(token 库+SDK 双源自愈)。"""
    s = Settings()
    s = s.model_copy(update={"upload_root": tmp_path / "up"})
    bridge = Bridge(s, asyncio.get_running_loop(), contacts=_ExplodingContacts())
    bridge._on_message(sdk_msg(text="救我", context_token="tok"))

    msg = await asyncio.wait_for(bridge.queue.get(), timeout=1)
    assert msg.text == "救我"
    assert msg.sender_name == ""  # get_name 炸了给空,不炸管道


def test_单条消息处理异常只丢该条_bot循环不退():
    """P1-3 根修:_on_message 整体异常降级为丢一条,不再退出 bot 循环。"""
    s = Settings()
    bridge = Bridge(s, asyncio.new_event_loop())
    bridge.bot = SimpleNamespace(
        messages=lambda: iter([object(), object()]))
    calls = []

    def fake_on_message(m):
        calls.append(m)
        if len(calls) == 1:
            raise RuntimeError("意外炸了")

    bridge._on_message = fake_on_message
    bridge._bot_loop()
    assert len(calls) == 2, "第一条炸了,第二条必须继续处理"
    assert bridge.state != "error", "单条异常不得把 bot 置为 error"
