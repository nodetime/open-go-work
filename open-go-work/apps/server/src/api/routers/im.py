"""IM 页数据面:全部渠道的会话/群清单(只读)。

清单 = 已登记的 IM 端点(飞书/钉钉,带会话类型与名称)+ 微信会话(靠当前项目指针发现,名称取通讯录)。
GET 绝不创建项目或写指针:当前项目只读 sender_state,没有指针就如实显示「未指定」。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from fastapi import APIRouter, Request
from pydantic import BaseModel

from api.auth import require_admin
from api.state import state
from domain.im_endpoint import KIND_GROUP, KIND_P2P
from domain.message import channel_of_sender
from domain.timeutil import to_display

router = APIRouter()

#: 会话键里能直接读出会话类型的渠道前缀;其余(飞书)要等首条消息采集
_KIND_BY_PREFIX = {"dingtalk:g:": KIND_GROUP, "dingtalk:u:": KIND_P2P}


class ProjectRef(BaseModel):
    id: int
    name: str


class EndpointItem(BaseModel):
    sender: str
    channel: str
    kind: str
    display_name: str
    project: ProjectRef | None
    last_active: str | None


@dataclass(slots=True)
class _Draft:
    sender: str
    channel: str
    kind: str
    display_name: str


def _kind_of(sender: str, collected: str) -> str:
    if collected:
        return collected
    for prefix, kind in _KIND_BY_PREFIX.items():
        if sender.startswith(prefix):
            return kind
    if channel_of_sender(sender) == "ilink":
        return KIND_P2P  # 微信机器人此处只有单聊会话
    return ""


@router.get("/api/im/endpoints", response_model=list[EndpointItem])
async def im_endpoints(request: Request) -> list[EndpointItem]:
    require_admin(request)
    st = state(request)
    drafts: dict[str, _Draft] = {
        e.sender: _Draft(e.sender, e.channel, _kind_of(e.sender, e.kind), e.display_name)
        for e in st.projects.list_endpoints()
    }
    pointers = st.projects.current_pointers()
    for sender in pointers:
        if sender not in drafts and channel_of_sender(sender) == "ilink":
            drafts[sender] = _Draft(sender, "ilink", KIND_P2P, st.contacts.get_name(sender))
    names = {p.id: p.name for p in st.projects.list_all()}
    active: dict[str, datetime] = st.ledger.last_inbound_at(list(drafts))
    items = [
        EndpointItem(
            sender=d.sender,
            channel=d.channel,
            kind=d.kind,
            display_name=d.display_name,
            project=(
                ProjectRef(id=pointers[d.sender], name=names.get(pointers[d.sender], ""))
                if d.sender in pointers
                else None
            ),
            last_active=to_display(active[d.sender], "%Y-%m-%d %H:%M")
            if d.sender in active
            else None,
        )
        for d in drafts.values()
    ]
    # 最近活跃在前;没有活动记录的沉底。先按会话键定序再按时间稳定倒排,同档顺序可预期
    items.sort(key=lambda i: i.sender)
    items.sort(key=lambda i: i.last_active or "", reverse=True)
    return items
