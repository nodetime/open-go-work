"""领域值对象:项目(控制平面锚点)。纯 Python,零框架。

一切运行资源(会话/工作区/技能包/流水/未来的容器卷)挂在项目上;
CC 只是项目雇来的执行者,在哪执行由 executor 字段决定。
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Project:
    id: int
    sender: str
    name: str  # 显示名(可中文,≤30;缺省 pro-{slug})
    cwd: str
    slug: str = ""  # 英文标识(必填唯一;旧数据回填,空=域外构造)
    executor: str = "local"  # local | docker | remote(执行平面预留)
    # 项目级 Langfuse 观测(非必开能力):关联的 Langfuse 项目与开关
    langfuse_project_id: str | None = None
    observability_enabled: bool = False
    # 归属节点(open_workd_node.id);None = 服务器。cwd 此时是节点上的绝对路径
    node_id: int | None = None
