"""领域值对象:会话(项目下的对话线)。纯 Python,零框架。"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ChatSession:
    id: int
    project_id: int
    title: str
    cc_session_id: str | None = None  # CC 转录 session id(--resume 锚点)
    model_alias: str | None = None  # 会话级模型覆盖;None = 跟随默认
    updated_at: str = ""  # ISO 文本;API 展示用,领域逻辑不依赖
