"""IM 会话认领:同一会话重复来信不再重复写库(每条消息 2 次写入 -> 首条之后 0 次)。"""
from __future__ import annotations

from application.im_claim import ImClaimer


class CountingProjects:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def assign_unowned(self, sender: str, tenant_id: int | None, owner_user_id: int | None) -> int:
        self.calls.append(("assign", sender))
        return 0

    def bind_endpoint(self, sender: str, channel: str, *, tenant_id: int | None,
                      owner_user_id: int | None) -> None:
        self.calls.append(("bind", sender, channel, tenant_id, owner_user_id))

    def ensure_default(self, sender: str) -> object:
        self.calls.append(("ensure", sender))
        return object()


def test_should_write_ownership_only_on_first_claim_of_a_sender() -> None:
    projects = CountingProjects()
    claimer = ImClaimer(projects)  # type: ignore[arg-type]
    claimer.claim("feishu:oc_1", 1, 1)
    claimer.claim("feishu:oc_1", 1, 1)
    claimer.claim("feishu:oc_1", 1, 1)
    kinds = [c[0] for c in projects.calls]
    assert kinds.count("assign") == 1 and kinds.count("bind") == 1
    assert kinds.count("ensure") == 3  # 项目解析每条都做:当前项目可能被 /切换 改过


def test_should_claim_again_when_the_owner_changes() -> None:
    projects = CountingProjects()
    claimer = ImClaimer(projects)  # type: ignore[arg-type]
    claimer.claim("feishu:oc_1", 1, 1)
    claimer.claim("feishu:oc_1", 2, 5)  # 机器人被换了所有者重新绑定
    assert [c[0] for c in projects.calls].count("bind") == 2


def test_should_name_the_channel_from_the_sender_prefix() -> None:
    projects = CountingProjects()
    ImClaimer(projects).claim("dingtalk:g:c1", 1, 1)  # type: ignore[arg-type]
    assert ("bind", "dingtalk:g:c1", "dingtalk", 1, 1) in projects.calls
