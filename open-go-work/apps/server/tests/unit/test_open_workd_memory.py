"""节点内存遥测:压力分级(纯函数)+ 心跳落注册表 + 机器接口带出。"""
from __future__ import annotations

import pytest
from test_open_workd_machines import ADMIN, Env, enroll_with_label, env  # noqa: F401
from test_open_workd_server import heartbeat_params, rpc

from modules.open_workd.domain.machine import (
    MemoryLevel,
    NodeMemory,
    memory_level,
    used_percent,
)

GIB = 1024**3


@pytest.mark.parametrize(
    ("available_gib", "expected"),
    [(8, MemoryLevel.ok), (1.4, MemoryLevel.warn), (0.3, MemoryLevel.critical)],
)
def test_should_grade_pressure_by_used_ratio_when_memory_reported(
    available_gib: float, expected: MemoryLevel
) -> None:
    memory = NodeMemory(
        total_bytes=10 * GIB, available_bytes=int(available_gib * GIB), process_rss_bytes=1)
    assert memory_level(memory) is expected


def test_should_report_zero_percent_when_total_is_zero() -> None:
    assert used_percent(NodeMemory(0, 0, 0)) == 0


def test_should_expose_memory_on_machine_list_when_node_heartbeat_carries_it(env: Env) -> None:  # noqa: F811
    node = enroll_with_label(env, "bj", "remote")
    with env.live(node) as ws:
        reply = rpc(ws, "h1", "node.heartbeat", {
            **heartbeat_params("running"),
            "memory": {
                "total_bytes": 10 * GIB, "available_bytes": 1 * GIB,
                "process_rss_bytes": 50_000_000},
        })
        assert reply["result"] == {"ok": True}
        item = env.client.get("/api/open-workd/machines", headers=ADMIN).json()[1]
    assert item["memory"]["total_bytes"] == 10 * GIB
    assert item["memory"]["used_percent"] == 90
    assert item["memory"]["level"] == "warn"


def test_should_report_memory_null_when_node_never_reported(env: Env) -> None:  # noqa: F811
    node = enroll_with_label(env, "old", "remote")
    with env.live(node) as ws:
        rpc(ws, "h1", "node.heartbeat", heartbeat_params("running"))
        item = env.client.get("/api/open-workd/machines", headers=ADMIN).json()[1]
    assert item["memory"] is None


def test_should_drop_memory_when_node_goes_offline(env: Env) -> None:  # noqa: F811
    node = enroll_with_label(env, "bj", "remote")
    with env.live(node) as ws:
        rpc(ws, "h1", "node.heartbeat", {
            **heartbeat_params("running"),
            "memory": {"total_bytes": GIB, "available_bytes": GIB, "process_rss_bytes": 1},
        })
    item = env.client.get("/api/open-workd/machines", headers=ADMIN).json()[1]
    assert item["memory"] is None
