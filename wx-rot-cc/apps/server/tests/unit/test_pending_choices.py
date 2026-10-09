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


def test_offer带numbers_数字对应真实轮号而非位次():
    """rewind 菜单:倒序展示,行首数字=真实轮号,回数字按轮号消费。"""
    pc = PendingChoices()
    menu = pc.offer(
        "u1", "rewind", [None, "3", "2", "1"],
        ["取消", "第三问", "第二问", "第一问"], numbers=[0, 3, 2, 1],
    )
    assert "3. 第三问" in menu and "1. 第一问" in menu  # 倒序且序号=轮号
    assert pc.take("u1", "2") == ("rewind", "2")  # 回 2 = 轮号 2,不是第 2 行
    assert pc.take("u1", "2") is None  # 消费即清


def test_offer带numbers_菜单外数字不消费():
    pc = PendingChoices()
    pc.offer("u1", "rewind", [None, "5", "4"],
             ["取消", "第五问", "第四问"], numbers=[0, 5, 4])
    assert pc.take("u1", "1") is None  # 1 不在菜单(轮号 1 更早被截掉),放行不劫持
    assert pc.take("u1", "0") == ("rewind", None)  # 0 恒为取消


def test_过期作废():
    pc = PendingChoices(ttl_sec=0.05)
    pc.offer("u1", "model", [None, "m1"], ["取消", "快"])
    time.sleep(0.1)
    assert pc.take("u1", "1") is None
