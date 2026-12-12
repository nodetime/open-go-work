"""IM 会话认领:登记会话所有者并解析其项目。

每条入站消息都会走这里,所以把「只需做一次」的写操作(补归属、登记端点)按 sender 记在进程内:
同一会话同一所有者的重复来信只剩项目解析(它要读最新的当前项目指针,不能缓存)。
所有者变化(机器人换绑)会使记忆失效,重新写一次。
"""
from __future__ import annotations

from application.ports import ProjectStore
from domain.im_endpoint import KIND_GROUP, KIND_P2P
from domain.message import InboundMessage, channel_of_sender

PROFILE_NAME_MAX = 64
MEMO_CAPACITY = 4096  # 群/单聊会话数的量级上限,超出就整体清空重新记(只是多写几次库)


class ImClaimer:
    def __init__(self, projects: ProjectStore) -> None:
        self._projects = projects
        self._claimed: dict[str, tuple[int | None, int | None]] = {}
        self._profiles: dict[str, tuple[str, str]] = {}

    def observe(self, msg: InboundMessage) -> None:
        """记下会话类型与名称(IM 页展示用)。仅在资料变化时写库;群名改了会跟着更新。"""
        if msg.channel == "ilink":
            return
        kind = KIND_GROUP if msg.is_group else KIND_P2P
        name = (msg.chat_title if msg.is_group else msg.sender_name).strip()[:PROFILE_NAME_MAX]
        profile = (kind, name)
        if self._profiles.get(msg.sender) == profile:
            return
        if self._projects.update_endpoint_profile(msg.sender, kind, name):
            if len(self._profiles) >= MEMO_CAPACITY:
                self._profiles.clear()
            self._profiles[msg.sender] = profile

    def claim(self, sender: str, tenant_id: int | None, owner_user_id: int | None) -> None:
        owner = (tenant_id, owner_user_id)
        if self._claimed.get(sender) != owner:
            # 先登记所有者再解析项目:有所有者的会话共用其「默认」项目,不再每个会话新建一个
            self._projects.assign_unowned(sender, tenant_id, owner_user_id)  # 绑定前遗留项目补归属
            self._projects.bind_endpoint(
                sender, channel_of_sender(sender), tenant_id=tenant_id, owner_user_id=owner_user_id)
            if len(self._claimed) >= MEMO_CAPACITY:
                self._claimed.clear()
            self._claimed[sender] = owner
        self._projects.ensure_default(sender)
