"""接口层 DTO(Pydantic 仅在此层出现,domain 保持纯 Python)。"""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel


class MessageRecordItem(BaseModel):
    record_id: int
    direction: str  # "in" | "out"
    sender: str
    sender_name: str
    text: str
    status: str
    duration_sec: float
    detail: str
    in_reply_to: int | None
    created_at: datetime | None


class ContactItem(BaseModel):
    sender: str
    display_name: str


class SubscriptionItem(BaseModel):
    code: str
    sender: str | None
    display_name: str
    state: str  # "pending" | "active"
    created_at: str
    bound_at: str


class StatusResponse(BaseModel):
    state: str
    logged_in: bool
    qrcode_url: str | None
    last_error: str | None
    last_message_at: float | None
    stats: dict[str, int]
    queue_size: int
    uptime_sec: float
