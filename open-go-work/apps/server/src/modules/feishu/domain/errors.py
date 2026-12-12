"""飞书域错误。扫码三种结局各有专属类型,状态机据此落不同终态。"""

from __future__ import annotations


class FeishuError(Exception):
    pass


class RegistrationDenied(FeishuError):
    """用户在飞书里拒绝了授权。"""


class RegistrationExpired(FeishuError):
    """二维码过期或轮询超时。"""


class RegistrationFailed(FeishuError):
    """其他失败(网络、协议、被取消)。"""
