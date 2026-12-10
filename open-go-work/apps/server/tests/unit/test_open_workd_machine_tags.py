"""机器标签:领域规则(纯函数)、接口、迁移 e023、吊销重装时标签跟着迁。"""

# 复用 test_open_workd_machines 的 env 夹具(按名字导入),F811 是 pytest 夹具的固有写法
# ruff: noqa: F811
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from alembic import command
from test_open_workd_machines import alembic_cfg, env, seed_e020_schema  # noqa: F401
from test_open_workd_server import ADMIN, Env

from infrastructure.db import make_engine
from modules.open_workd import SqliteOpenWorkdStore
from modules.open_workd.domain.machine_tags import (
    MAX_USER_TAGS,
    InvalidTags,
    matches_all,
    normalize_user_tags,
    server_system_tags,
    system_tags,
)

MACHINES = "/api/open-workd/machines"


# ------------------------------------------------------------ 领域规则
def test_should_trim_lowercase_and_dedupe_keeping_order_when_normalizing() -> None:
    assert normalize_user_tags([" GPU ", "build-box", "gpu", "a.b_c"]) == (
        "gpu",
        "build-box",
        "a.b_c",
    )


@pytest.mark.parametrize(
    "bad",
    ["", " ", "中文", "-lead", ".lead", "has space", "x" * 33, "a/b", "a:b"],
    ids=["empty", "blank", "cjk", "dash-lead", "dot-lead", "space", "too-long", "slash", "colon"],
)
def test_should_reject_tag_when_it_does_not_match_the_pattern(bad: str) -> None:
    with pytest.raises(InvalidTags):
        normalize_user_tags([bad])


def test_should_accept_tag_of_exactly_32_chars() -> None:
    assert normalize_user_tags(["a" * 32]) == ("a" * 32,)


def test_should_reject_more_than_max_user_tags_after_dedupe() -> None:
    normalize_user_tags([f"t{n}" for n in range(MAX_USER_TAGS)])  # 恰好上限:通过
    with pytest.raises(InvalidTags):
        normalize_user_tags([f"t{n}" for n in range(MAX_USER_TAGS + 1)])
    # 重复项先去重再数:10 个不同 + 重复仍然合法
    assert len(normalize_user_tags([f"t{n}" for n in range(MAX_USER_TAGS)] * 2)) == MAX_USER_TAGS


def test_should_derive_os_arch_and_passed_capability_tags_for_a_node() -> None:
    items = [
        {"id": "docker", "ok": True},
        {"id": "claude", "ok": False},  # 没通过不打标签
        {"id": "pty", "ok": True},
        {"id": "git", "ok": True},  # 不在映射里的评估项忽略
    ]
    assert system_tags("linux", "x64", items) == ("os-linux", "arch-x64", "docker", "pty")


def test_should_omit_os_and_arch_tags_when_node_never_said_hello() -> None:
    assert system_tags(None, None, None) == ()
    assert system_tags("", "", []) == ()


def test_should_normalize_odd_os_and_arch_values_into_tag_form() -> None:
    assert system_tags("darwin", "arm64", None) == ("os-darwin", "arch-arm64")
    assert system_tags("Win32", "X64", None) == ("os-win32", "arch-x64")
    assert system_tags("weird os!", "x64", None) == ("arch-x64",)  # 无法规范成标签的忽略


@pytest.mark.parametrize(
    ("system", "machine", "expected"),
    [
        ("Linux", "x86_64", ("os-linux", "arch-x64")),
        ("Linux", "aarch64", ("os-linux", "arch-arm64")),
        ("Darwin", "arm64", ("os-darwin", "arch-arm64")),
        ("Windows", "AMD64", ("os-win32", "arch-x64")),  # 与 Node 的 process.platform 同口径
        ("Linux", "riscv64", ("os-linux",)),
    ],
)
def test_should_map_python_platform_to_node_style_tags_for_the_server(
    system: str, machine: str, expected: tuple[str, ...]
) -> None:
    assert server_system_tags(system, machine) == expected


def test_should_match_only_when_all_required_tags_are_present() -> None:
    assert matches_all(["gpu", "docker"], ["docker", "gpu", "x"]) is True
    assert matches_all(["gpu", "docker"], ["gpu"]) is False
    assert matches_all([], ["anything"]) is True


# ------------------------------------------------------------ 接口
def put_tags(env: Env, machine_id: str, tags: list[str]) -> Any:
    return env.client.put(f"{MACHINES}/{machine_id}/tags", json={"tags": tags}, headers=ADMIN)


def hello(env: Env, node_id: int, os_name: str = "linux", arch: str = "x64") -> None:
    SqliteOpenWorkdStore(env.engine).mark_hello(
        node_id,
        open_workd_version="0.1.0",
        os=os_name,
        arch=arch,
        node_runtime="v24.1.0",
        state="running",
        now=env.clock(),
    )


def test_should_set_and_return_user_tags_with_system_tags_on_node_detail(env: Env) -> None:
    node = env.enroll("n1")
    hello(env, node.node_id)
    response = put_tags(env, str(node.node_id), ["GPU", "build-box"])
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["tags"] == ["gpu", "build-box"]
    assert body["system_tags"] == ["os-linux", "arch-x64", "docker"]  # docker 来自接入时的评估


def test_should_replace_tags_as_a_whole_and_allow_clearing(env: Env) -> None:
    node = env.enroll("n1")
    put_tags(env, str(node.node_id), ["a", "b"])
    assert put_tags(env, str(node.node_id), ["c"]).json()["tags"] == ["c"]
    assert put_tags(env, str(node.node_id), []).json()["tags"] == []


def test_should_show_tags_on_machine_list_for_server_and_nodes(env: Env) -> None:
    node = env.enroll("n1")
    assert put_tags(env, "server", ["host"]).status_code == 200
    put_tags(env, str(node.node_id), ["lab"])
    rows = {row["id"]: row for row in env.client.get(MACHINES, headers=ADMIN).json()}
    assert rows["server"]["tags"] == ["host"]
    assert rows[str(node.node_id)]["tags"] == ["lab"]
    assert any(tag.startswith("os-") for tag in rows["server"]["system_tags"])


def test_should_return_404_when_machine_unknown(env: Env) -> None:
    assert put_tags(env, "999", ["a"]).status_code == 404
    assert put_tags(env, "nope", ["a"]).status_code == 404


def test_should_return_409_when_machine_is_revoked(env: Env) -> None:
    node = env.enroll("n1")
    put_tags(env, str(node.node_id), ["keep"])
    assert env.client.post(f"{MACHINES}/{node.node_id}/revoke", headers=ADMIN).status_code == 200
    assert put_tags(env, str(node.node_id), ["x"]).status_code == 409
    # 吊销后只读,但已有标签还看得见
    detail = env.client.get(f"{MACHINES}/{node.node_id}", headers=ADMIN).json()
    assert detail["tags"] == ["keep"]


@pytest.mark.parametrize(
    "tags",
    [["bad tag"], ["中文"], [f"t{n}" for n in range(11)]],
    ids=["space", "cjk", "eleven"],
)
def test_should_return_422_when_tags_invalid(env: Env, tags: list[str]) -> None:
    node = env.enroll("n1")
    assert put_tags(env, str(node.node_id), tags).status_code == 422


def test_should_return_422_when_user_tag_clashes_with_a_system_tag(env: Env) -> None:
    node = env.enroll("n1")
    hello(env, node.node_id)
    response = put_tags(env, str(node.node_id), ["docker"])
    assert response.status_code == 422
    assert "docker" in response.text


def test_should_filter_machine_list_by_all_given_tags_including_system_tags(env: Env) -> None:
    one, two = env.enroll("n1"), env.enroll("n2")
    hello(env, one.node_id, arch="arm64")
    hello(env, two.node_id, arch="x64")
    put_tags(env, str(one.node_id), ["lab"])
    put_tags(env, str(two.node_id), ["lab", "gpu"])

    def ids(query: str) -> set[str]:
        return {row["id"] for row in env.client.get(f"{MACHINES}?{query}", headers=ADMIN).json()}

    assert ids("tag=lab") == {str(one.node_id), str(two.node_id)}
    assert ids("tag=lab&tag=gpu") == {str(two.node_id)}
    assert ids("tag=arch-arm64") == {str(one.node_id)}  # 系统标签也能筛
    assert ids("tag=lab&tag=arch-arm64&tag=gpu") == set()
    assert ids("tag=GPU") == {str(two.node_id)}  # 大小写不敏感
    assert len(ids("")) == 3  # 不筛 = 服务器 + 两个节点


def test_should_move_tags_to_the_new_node_when_node_is_replaced(env: Env) -> None:
    """吊销并重装会换节点编号:标签按编号存,不迁就会丢。"""
    old, new = env.enroll("old"), env.enroll("new")
    put_tags(env, str(old.node_id), ["lab", "gpu"])
    env.service.transfer_tags(old.node_id, new.node_id)
    assert env.client.get(f"{MACHINES}/{new.node_id}", headers=ADMIN).json()["tags"] == [
        "lab",
        "gpu",
    ]
    assert env.client.get(f"{MACHINES}/{old.node_id}", headers=ADMIN).json()["tags"] == []


# ------------------------------------------------------------ 迁移 e023
def test_should_create_tag_table_and_keep_rows_when_upgrading_to_e023(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = tmp_path / "m.sqlite"
    seed_e020_schema(db)
    cfg = alembic_cfg(db, monkeypatch)
    command.stamp(cfg, "e020")
    command.upgrade(cfg, "head")
    inspector = sa.inspect(sa.create_engine(f"sqlite:///{db}"))
    assert {"machine_id", "tag"} <= {c["name"] for c in inspector.get_columns("machine_tag")}
    conn = sqlite3.connect(db)
    assert conn.execute("SELECT name FROM open_workd_node").fetchone() == ("n",)
    conn.close()


def test_should_upgrade_without_error_when_table_already_built_by_create_all(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = tmp_path / "fresh.sqlite"
    SqliteOpenWorkdStore(make_engine(f"sqlite:///{db}"))  # create_all 已建出 machine_tag
    cfg = alembic_cfg(db, monkeypatch)
    command.stamp(cfg, "e022")
    command.upgrade(cfg, "head")


def test_should_drop_tag_table_when_downgrading_from_e023(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = tmp_path / "m.sqlite"
    seed_e020_schema(db)
    cfg = alembic_cfg(db, monkeypatch)
    command.stamp(cfg, "e020")
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "e022")
    assert "machine_tag" not in sa.inspect(sa.create_engine(f"sqlite:///{db}")).get_table_names()
