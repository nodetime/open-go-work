"""attachment_mirror 用例:key 派生 + 线程模型回归(ADR-009 双写)。"""

import pytest

from infrastructure.attachment_mirror import AttachmentMirror


def test_derive_key_派生与白名单同源(tmp_path):
    root = tmp_path / "work" / "p1"
    f = root / "uploads" / "x.png"
    assert AttachmentMirror.derive_key(f, root=root, tag="p1") == "attach/p1/uploads/x.png"
    assert AttachmentMirror.derive_key(tmp_path / "else", root=root, tag="p1") is None


def test_spawn_push无loop线程不炸不打断主链(tmp_path):
    """P0 回归(用户实报微信发图全丢):桥线程无事件循环调 spawn_push,
    修前 create_task 抛 RuntimeError 且打断 _save_attachment 附件链。"""
    import threading

    m = AttachmentMirror()
    err: list[Exception] = []

    def worker():
        try:
            m.spawn_push(tmp_path / "a.png", root=tmp_path, tag="wx")
        except Exception as e:  # 任何异常都算打断
            err.append(e)

    t = threading.Thread(target=worker)  # 普通线程:无事件循环
    t.start()
    t.join()
    assert err == []  # 静默降级,不打断调用方


@pytest.mark.asyncio
async def test_push未配置时静默禁用(tmp_path):
    """凭证未配置:push 直接返回(不炸不重试),镜像尽力而为语义。"""
    m = AttachmentMirror(env_path=tmp_path / "nope.env")
    await m.push(tmp_path / "a.png", root=tmp_path, tag="wx")  # 不抛即过


def test_should_not_touch_sys_path_when_importing():
    """oss2 是服务依赖:不能再把用户站点插到 sys.path 首位(会遮住 venv 的锁定版本)。"""
    from pathlib import Path as _P

    import infrastructure.attachment_mirror as am

    assert "sys.path" not in _P(am.__file__).read_text(encoding="utf-8")
