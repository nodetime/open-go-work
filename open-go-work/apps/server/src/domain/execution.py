"""项目执行归属的领域错误:远端项目(归属 open-workd 节点)在入口处的两类拒绝。

接口层把它们转成 HTTP 409(detail.code 见常量),IM 链转成可读回复;
定义在共享内核,远端适配器(open_workd 域)与控制面各层都能抛/接而不互相依赖。
"""
from __future__ import annotations

from typing import Any, Final

CODE_MACHINE_UNAVAILABLE: Final = "machine_unavailable"
CODE_REMOTE_UNSUPPORTED: Final = "remote_unsupported"


class MachineUnavailable(Exception):
    """归属机器当前不可用(离线、评估未过、已吊销等):机器名与展示态随错误带出。"""

    def __init__(self, machine: str, state: str, message: str) -> None:
        super().__init__(message)
        self.machine = machine
        self.state = state
        self.message = message


class RemoteUnsupported(Exception):
    """该能力依赖控制面本机文件系统(转录、OSS 镜像等),远端项目本期不支持。"""

    def __init__(self, feature: str, message: str | None = None) -> None:
        text = message or f"远端项目暂不支持:{feature}"
        super().__init__(text)
        self.feature = feature
        self.message = text


NODE_ID_KWARG: Final = "node_id"


def placement_kwargs(node_id: int | None) -> dict[str, Any]:
    """ClaudeRunner.run/compact 的归属机器参数:服务器项目不带该键。

    不带而非传 None:既有 runner 实现与测试替身不认识 node_id,服务器项目的调用签名一字不变。
    """
    return {} if node_id is None else {NODE_ID_KWARG: node_id}
