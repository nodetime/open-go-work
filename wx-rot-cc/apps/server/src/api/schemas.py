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


class SkillPackItem(BaseModel):
    name: str
    title: str
    alias: str
    keywords: list[str]
    always_on: bool


class ProjectItem(BaseModel):
    id: int
    sender: str
    name: str
    cwd: str
    executor: str
    current: bool
    pack_count: int
    has_session: bool


class StatusResponse(BaseModel):
    state: str
    logged_in: bool
    qrcode_url: str | None
    last_error: str | None
    last_message_at: float | None
    stats: dict[str, int]
    queue_size: int
    uptime_sec: float
