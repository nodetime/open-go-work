"""钉钉域错误。"""

from __future__ import annotations


class DingtalkError(Exception):
    pass


class ReplyUnavailable(DingtalkError):
    """这条消息的 sessionWebhook 缺失或已过期(重启后、超过约 2 小时):改用开放接口主动发送。"""
