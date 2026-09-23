"""回数字选择:内存态、120s TTL、纯数字消费。"""
import time

from application.pending_choices import PendingChoices


def test_offer返回菜单_take消费():
    pc = PendingChoices()
    menu = pc.offer("u1", "session", [None, "s1", "s2"], ["取消", "线1", "线2"])
    assert "1." in menu and "线1" in menu
    assert pc.take("u1", "2") == ("session", "s2")
    assert pc.take("u1", "2") is None  # 消费即清


def test_非纯数字不消费_他人不串():
    pc = PendingChoices()
    pc.offer("u1", "model", [None, "m1"], ["取消", "快"])
    assert pc.take("u1", "2 个文件") is None
    assert pc.take("u2", "1") is None
    assert pc.take("u1", "0") == ("model", None)


def test_过期作废():
    pc = PendingChoices(ttl_sec=0.05)
    pc.offer("u1", "model", [None, "m1"], ["取消", "快"])
    time.sleep(0.1)
    assert pc.take("u1", "1") is None
