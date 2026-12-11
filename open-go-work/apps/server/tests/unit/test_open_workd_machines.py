"""机器与项目模型:可用性规则、机器接口、项目绑定节点、迁移 e023。"""
from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_open_workd_server import (
    ADMIN,
    SERVER_ROOT,
    Env,
    FakeClock,
    FakeMonotonic,
    Node,
    assessment,
    hello_params,
    rpc,
)

from api.routes import router as api_router
from config import Settings
from infrastructure.db import make_engine
from infrastructure.repositories import (
    SqliteProjectStore,
    SqliteSessionStore,
    SqliteSkillPackStore,
)
from modules.open_workd import OpenWorkdService, SqliteOpenWorkdStore, open_workd_router
from modules.open_workd.domain.machine import (
    REASON_ASSESSMENT_BLOCKED,
    REASON_CLAUDE_MISSING,
    REASON_DEGRADED,
    REASON_OFFLINE,
    REASON_PENDING,
    REASON_REVOKED,
    Availability,
    AvailabilityStatus,
    cwd_within_work_dirs,
    machine_availability,
)

SERVER_NAME = "ogw-host"
WORK_DIR = "/srv/work"


@pytest.fixture()
def env(tmp_path: Path) -> Iterator[Env]:
    engine = make_engine(f"sqlite:///{tmp_path}/t.db")
    clock = FakeClock()
    service = OpenWorkdService(
        SqliteOpenWorkdStore(engine), clock=clock, assess_timeout=2.0, server_name=SERVER_NAME
    )
    app = FastAPI()
    app.include_router(open_workd_router)
    app.include_router(api_router)
    app.state.settings = Settings(_env_file=None, admin_key="k")
    app.state.open_workd = service
    app.state.projects = SqliteProjectStore(engine, work_root=tmp_path / "work")
    app.state.sessions = SqliteSessionStore(engine)
    app.state.skill_packs = SqliteSkillPackStore(engine)
    with TestClient(app) as client:
        yield Env(client, service, engine, clock, FakeMonotonic())


def get(env: Env, path: str) -> Any:
    response = env.client.get(path, headers=ADMIN)
    assert response.status_code == 200, response.text
    return response.json()


def create_project(env: Env, name: str, **params: Any) -> Any:
    return env.client.post(
        "/api/projects",
        # 主干起新建项目必须带英文名 slug;测试里的项目名本身就是合法 slug
        params={"sender": "u1", "slug": name, "name": name, **params},
        headers=ADMIN,
    )


def enroll_with_label(env: Env, name: str, label: str | None) -> Node:
    key = Ed25519PrivateKey.generate()
    body = env.enroll_body(env.issue_token(name), key, name)
    if label is not None:
        body["label"] = label
    response = env.client.post("/api/open-workd/enroll", json=body)
    assert response.status_code == 200, response.text
    return Node(key, response.json()["node_id"])


# ------------------------------------------------------------ 可用性规则(纯函数)
@pytest.mark.parametrize(
    ("state", "verdict", "revoked", "expected"),
    [
        ("running", "ready", False, Availability(AvailabilityStatus.available)),
        ("running", "conditional", False, Availability(AvailabilityStatus.available)),
        ("degraded", "ready", False, Availability(AvailabilityStatus.available, REASON_DEGRADED)),
        ("waiting", "blocked", False,
         Availability(AvailabilityStatus.readonly, REASON_ASSESSMENT_BLOCKED)),
        ("running", "blocked", False,
         Availability(AvailabilityStatus.readonly, REASON_ASSESSMENT_BLOCKED)),
        ("stale", "ready", False, Availability(AvailabilityStatus.readonly, REASON_OFFLINE)),
        ("disabled", "ready", False, Availability(AvailabilityStatus.readonly, REASON_OFFLINE)),
        ("pending", None, False, Availability(AvailabilityStatus.readonly, REASON_PENDING)),
        ("disabled", "ready", True, Availability(AvailabilityStatus.unassigned, REASON_REVOKED)),
        ("running", "ready", True, Availability(AvailabilityStatus.unassigned, REASON_REVOKED)),
        # 离线优先于评估未过:机器连不上时先告诉用户它离线
        ("stale", "blocked", False, Availability(AvailabilityStatus.readonly, REASON_OFFLINE)),
    ],
)
def test_should_follow_spec_17_3_when_computing_machine_availability(
    state: str, verdict: str | None, revoked: bool, expected: Availability
) -> None:
    assert machine_availability(state, verdict, revoked) == expected


@pytest.mark.parametrize(
    ("claude_ok", "expected"),
    [
        # 体检 claude 项失败 → 只读 + 装机命令(2026-12-11:spawn ENOENT 前置)
        (False, Availability(AvailabilityStatus.readonly, REASON_CLAUDE_MISSING)),
        (True, Availability(AvailabilityStatus.available)),
        # None = 无体检/老节点没这项:不参与判定
        (None, Availability(AvailabilityStatus.available)),
    ],
)
def test_should_flag_readonly_when_claude_missing_in_assessment(
    claude_ok: bool | None, expected: Availability
) -> None:
    assert machine_availability("running", "ready", False, claude_ok=claude_ok) == expected


@pytest.mark.parametrize(
    ("cwd", "allowed"),
    [
        (WORK_DIR, True),
        (f"{WORK_DIR}/proj/a", True),
        (f"{WORK_DIR}/", True),
        (f"{WORK_DIR}-other/x", False),
        (f"{WORK_DIR}/../etc", False),
        ("relative/path", False),
        ("/srv", False),
        ("D:\\work\\p1", False),
    ],
)
def test_should_check_prefix_on_path_boundary_when_validating_posix_cwd(
    cwd: str, allowed: bool
) -> None:
    assert cwd_within_work_dirs(cwd, [WORK_DIR]) is allowed


def test_should_compare_windows_paths_case_insensitively_when_roots_are_drive_paths() -> None:
    assert cwd_within_work_dirs("d:/Work/p1", ["D:\\work"]) is True
    assert cwd_within_work_dirs("D:\\workshop", ["D:\\work"]) is False


# ------------------------------------------------------------ 机器列表
def test_should_put_server_first_with_hostname_when_listing_machines(env: Env) -> None:
    env.enroll("n1")
    machines = get(env, "/api/open-workd/machines")
    server = machines[0]
    assert (server["id"], server["kind"], server["name"], server["online"]) == (
        "server", "server", SERVER_NAME, True)
    assert server["availability"] == "available"
    assert [m["name"] for m in machines[1:]] == ["n1"]


def test_should_use_label_as_kind_and_default_remote_when_label_omitted(env: Env) -> None:
    enroll_with_label(env, "mine", "local")
    enroll_with_label(env, "box", None)
    kinds = {m["name"]: m["kind"] for m in get(env, "/api/open-workd/machines")[1:]}
    assert kinds == {"mine": "local", "box": "remote"}


def test_should_count_projects_per_machine_when_listing(env: Env) -> None:
    node = env.enroll("n1")
    with env.live(node, work_dirs=[WORK_DIR]):
        assert create_project(env, "srv").status_code == 200
        assert create_project(
            env, "r1", node_id=node.node_id, cwd=f"{WORK_DIR}/r1").status_code == 200
        assert create_project(
            env, "r2", node_id=node.node_id, cwd=f"{WORK_DIR}/r2").status_code == 200
    machines = get(env, "/api/open-workd/machines")
    assert [(m["id"], m["project_count"]) for m in machines] == [
        ("server", 1), (str(node.node_id), 2)]


def test_should_expose_node_fields_when_listing_machines(env: Env) -> None:
    node = env.enroll("n1")
    with env.live(node, work_dirs=[WORK_DIR]):
        item = get(env, "/api/open-workd/machines")[1]
    assert (item["online"], item["state"], item["latest_verdict"], item["model_source"]) == (
        True, "running", "ready", "gateway")
    assert (item["os"], item["arch"], item["open_workd_version"]) == ("linux", "x64", "0.1.0")
    # 2026-12-11:白名单暴露给表单(预填路径/提示围栏用);服务器行为空列表
    assert item["work_dirs"] == [WORK_DIR]
    assert get(env, "/api/open-workd/machines")[0]["work_dirs"] == []


def test_should_flag_readonly_when_claude_missing_in_hello(env: Env) -> None:
    """体检 claude 项失败 → 机器只读 + 装机命令上屏(spawn ENOENT 前置)。"""
    node = env.enroll("n1")
    no_claude = dict(assessment())
    no_claude["items"] = assessment()["items"] + [
        {"id": "claude", "level": "soft", "ok": False,
         "detail": "未找到 claude", "fix": "npm install -g @anthropic-ai/claude-code"}]
    with env.online(node) as ws:
        reply = rpc(ws, "hello-1", "node.hello", hello_params(
            work_dirs=[WORK_DIR], assessment=no_claude))
        assert reply["result"]["accepted"] is True, reply
        item = get(env, "/api/open-workd/machines")[1]  # 在线窗口内查:离线态优先级更高
    assert item["availability"] == "readonly"
    assert "未安装 Claude Code" in item["reason"]
    assert "npm install -g" in item["reason"]


def test_should_default_cwd_to_first_work_dir_when_omitted(env: Env) -> None:
    """路径自动拼:cwd 省略 → <第一个 work_dir>/<slug>;相对路径同理补全。"""
    node = env.enroll("n1")
    with env.live(node, work_dirs=[WORK_DIR]):
        assert create_project(env, "auto1", node_id=node.node_id).status_code == 200
        assert create_project(
            env, "auto2", node_id=node.node_id, cwd="auto2").status_code == 200
    from sqlalchemy import text as _text

    with env.engine.begin() as conn:
        rows = dict(conn.execute(
            _text("SELECT slug, cwd FROM project WHERE node_id=:n"), {"n": node.node_id}
        ).all())
    assert rows == {"auto1": f"{WORK_DIR}/auto1", "auto2": f"{WORK_DIR}/auto2"}


def test_should_require_admin_when_reading_machines(env: Env) -> None:
    assert env.client.get("/api/open-workd/machines").status_code == 401


# ------------------------------------------------------------ 机器详情
def test_should_return_server_detail_without_assessment_when_id_is_server(env: Env) -> None:
    create_project(env, "srv")
    detail = get(env, "/api/open-workd/machines/server")
    assert detail["assessment"] is None
    assert [p["name"] for p in detail["projects"]] == ["srv"]


def test_should_return_assessment_items_and_projects_when_node_detail(env: Env) -> None:
    node = env.enroll("n1")
    with env.live(node, work_dirs=[WORK_DIR]):
        create_project(env, "r1", node_id=node.node_id, cwd=f"{WORK_DIR}/r1")
        detail = get(env, f"/api/open-workd/machines/{node.node_id}")
    assert detail["assessment"]["verdict"] == "ready"
    assert [i["id"] for i in detail["assessment"]["items"]] == ["node", "docker"]
    assert [p["name"] for p in detail["projects"]] == ["r1"]


def test_should_return_404_when_machine_unknown(env: Env) -> None:
    assert env.client.get("/api/open-workd/machines/99", headers=ADMIN).status_code == 404
    assert env.client.get("/api/open-workd/machines/nope", headers=ADMIN).status_code == 404


# ------------------------------------------------------------ PATCH
def patch(env: Env, node_id: int, body: dict[str, Any]) -> Any:
    return env.client.patch(f"/api/open-workd/machines/{node_id}", json=body, headers=ADMIN)


def test_should_update_name_and_label_when_patched(env: Env) -> None:
    node = env.enroll("n1")
    response = patch(env, node.node_id, {"name": "renamed", "label": "local"})
    assert response.status_code == 200
    assert (response.json()["name"], response.json()["kind"]) == ("renamed", "local")


def test_should_return_409_when_patched_name_taken(env: Env) -> None:
    env.enroll("n1")
    other = env.enroll("n2")
    assert patch(env, other.node_id, {"name": "n1"}).status_code == 409


def test_should_return_422_when_patch_body_empty(env: Env) -> None:
    node = env.enroll("n1")
    assert patch(env, node.node_id, {}).status_code == 422


def test_should_return_404_when_patching_unknown_node(env: Env) -> None:
    assert patch(env, 99, {"name": "x"}).status_code == 404


def test_should_persist_without_push_when_model_source_changed_offline(env: Env) -> None:
    node = env.enroll("n1")
    response = patch(env, node.node_id, {"model_source": "subscription"})
    assert response.status_code == 200
    assert response.json()["model_source"] == "subscription"


def test_should_push_gov_configure_when_model_source_changed_online(env: Env) -> None:
    node = env.enroll("n1")
    with env.live(node) as ws:
        outcome: dict[str, Any] = {}
        worker = threading.Thread(
            target=lambda: outcome.update(
                response=patch(env, node.node_id, {"model_source": "subscription"})
            )
        )
        worker.start()
        request = ws.receive_json()
        assert request["method"] == "gov.configure"
        assert request["params"] == {"model_source": "subscription"}
        ws.send_json({"jsonrpc": "2.0", "id": request["id"], "result": {"ok": True}})
        worker.join(timeout=5)
    assert outcome["response"].status_code == 200
    assert outcome["response"].json()["model_source"] == "subscription"


def test_should_keep_old_model_source_when_node_rejects_configure(env: Env) -> None:
    node = env.enroll("n1")
    with env.live(node) as ws:
        outcome: dict[str, Any] = {}
        worker = threading.Thread(
            target=lambda: outcome.update(
                response=patch(env, node.node_id, {"model_source": "subscription"})
            )
        )
        worker.start()
        request = ws.receive_json()
        ws.send_json({"jsonrpc": "2.0", "id": request["id"],
                      "error": {"code": -32602, "message": "nope"}})
        worker.join(timeout=5)
    assert outcome["response"].status_code == 502
    assert get(env, f"/api/open-workd/machines/{node.node_id}")["model_source"] == "gateway"


# ------------------------------------------------------------ 吊销
def test_should_mark_revoked_without_push_when_node_offline(env: Env) -> None:
    node = env.enroll("n1")
    response = env.client.post(f"/api/open-workd/machines/{node.node_id}/revoke", headers=ADMIN)
    assert response.status_code == 200
    assert (response.json()["state"], response.json()["availability"]) == (
        "disabled", "unassigned")


def test_should_send_gov_revoke_then_mark_revoked_when_node_online(env: Env) -> None:
    node = env.enroll("n1")
    with env.live(node) as ws:
        outcome: dict[str, Any] = {}
        worker = threading.Thread(
            target=lambda: outcome.update(response=env.client.post(
                f"/api/open-workd/machines/{node.node_id}/revoke", headers=ADMIN))
        )
        worker.start()
        request = ws.receive_json()
        assert request["method"] == "gov.revoke"
        ws.send_json({"jsonrpc": "2.0", "id": request["id"], "result": {"ok": True}})
        worker.join(timeout=5)
    assert outcome["response"].status_code == 200
    assert outcome["response"].json()["availability"] == "unassigned"


def test_should_mark_revoked_when_node_returns_error_on_revoke(env: Env) -> None:
    node = env.enroll("n1")
    with env.live(node) as ws:
        outcome: dict[str, Any] = {}
        worker = threading.Thread(
            target=lambda: outcome.update(response=env.client.post(
                f"/api/open-workd/machines/{node.node_id}/revoke", headers=ADMIN))
        )
        worker.start()
        request = ws.receive_json()
        ws.send_json({"jsonrpc": "2.0", "id": request["id"],
                      "error": {"code": -32603, "message": "boom"}})
        worker.join(timeout=5)
    assert outcome["response"].status_code == 200
    assert outcome["response"].json()["state"] == "disabled"


def test_should_report_project_unassigned_when_its_node_revoked(env: Env) -> None:
    node = env.enroll("n1")
    with env.live(node, work_dirs=[WORK_DIR]):
        create_project(env, "r1", node_id=node.node_id, cwd=f"{WORK_DIR}/r1")
    env.client.post(f"/api/open-workd/machines/{node.node_id}/revoke", headers=ADMIN)
    project = next(p for p in get(env, "/api/projects") if p["name"] == "r1")
    assert project["node_id"] == node.node_id
    assert project["machine"]["availability"] == "unassigned"


def test_should_reject_handshake_when_node_revoked(env: Env) -> None:
    node = env.enroll("n1")
    env.client.post(f"/api/open-workd/machines/{node.node_id}/revoke", headers=ADMIN)
    with env.connect(node) as ws:
        assert ws.receive_json()["type"] == "rejected"


def test_should_return_404_when_revoking_unknown_node(env: Env) -> None:
    assert env.client.post("/api/open-workd/machines/99/revoke", headers=ADMIN).status_code == 404


# ------------------------------------------------------------ hello 落库 work_dirs
def test_should_persist_work_dirs_when_node_hello_reports_them(env: Env) -> None:
    node = env.enroll("n1")
    with env.live(node, work_dirs=[WORK_DIR, "/data/x"]):
        pass
    stored = env.service._store.get_node(node.node_id)
    assert stored is not None and stored.work_dirs == (WORK_DIR, "/data/x")


def test_should_keep_stored_work_dirs_when_later_hello_omits_them(env: Env) -> None:
    node = env.enroll("n1")
    with env.live(node, work_dirs=[WORK_DIR]):
        pass
    with env.live(node):
        pass
    stored = env.service._store.get_node(node.node_id)
    assert stored is not None and stored.work_dirs == (WORK_DIR,)


# ------------------------------------------------------------ 项目
def test_should_keep_server_project_behavior_when_node_id_omitted(env: Env) -> None:
    response = create_project(env, "srv")
    assert response.status_code == 200
    project = response.json()["project"]
    assert project["node_id"] is None
    assert Path(project["cwd"]).is_dir()
    listed = next(p for p in get(env, "/api/projects") if p["name"] == "srv")
    assert listed["machine"]["id"] == "server"
    assert listed["machine"]["availability"] == "available"


def test_should_create_remote_project_when_cwd_in_whitelist_even_if_node_offline(env: Env) -> None:
    node = env.enroll("n1")
    with env.live(node, work_dirs=[WORK_DIR]):
        pass  # 断开后离线,白名单仍在库里
    response = create_project(env, "r1", node_id=node.node_id, cwd=f"{WORK_DIR}/r1")
    assert response.status_code == 200
    assert response.json()["project"]["cwd"] == f"{WORK_DIR}/r1"
    assert not Path(f"{WORK_DIR}/r1").exists()  # 控制面不建远端目录
    listed = next(p for p in get(env, "/api/projects") if p["name"] == "r1")
    assert listed["machine"]["availability"] == "readonly"
    assert listed["machine"]["name"] == "n1"


def test_should_carry_model_source_on_project_machine_ref(env: Env) -> None:
    node = env.enroll("n1")
    with env.live(node, work_dirs=[WORK_DIR]):
        pass
    assert patch(env, node.node_id, {"model_source": "subscription"}).status_code == 200
    create_project(env, "r1", node_id=node.node_id, cwd=f"{WORK_DIR}/r1")
    create_project(env, "srv")
    projects = {p["name"]: p for p in get(env, "/api/projects")}
    assert projects["r1"]["machine"]["model_source"] == "subscription"
    assert projects["srv"]["machine"]["model_source"] is None


def test_should_store_normalised_cwd_when_remote_cwd_has_dot_segments(env: Env) -> None:
    node = env.enroll("n1")
    with env.live(node, work_dirs=[WORK_DIR]):
        pass
    response = create_project(env, "r1", node_id=node.node_id, cwd=f"{WORK_DIR}/a/../r1//")
    assert response.json()["project"]["cwd"] == f"{WORK_DIR}/r1"


def test_should_read_nodes_once_when_listing_many_remote_projects(env: Env) -> None:
    node = env.enroll("n1")
    with env.live(node, work_dirs=[WORK_DIR]):
        pass
    for index in range(3):
        create_project(env, f"r{index}", node_id=node.node_id, cwd=f"{WORK_DIR}/r{index}")
    store = env.service._store
    calls = {"get_node": 0, "list_nodes": 0}
    original_get, original_list = store.get_node, store.list_nodes

    def counted_get(node_id: int) -> Any:
        calls["get_node"] += 1
        return original_get(node_id)

    def counted_list() -> Any:
        calls["list_nodes"] += 1
        return original_list()

    store.get_node = counted_get  # type: ignore[method-assign]
    store.list_nodes = counted_list  # type: ignore[method-assign]
    get(env, "/api/projects")
    assert calls == {"get_node": 0, "list_nodes": 1}


def test_should_return_422_when_remote_project_has_no_cwd(env: Env) -> None:
    node = env.enroll("n1")
    assert create_project(env, "r1", node_id=node.node_id).status_code == 422


def test_should_return_422_when_cwd_outside_whitelist(env: Env) -> None:
    node = env.enroll("n1")
    with env.live(node, work_dirs=[WORK_DIR]):
        pass
    assert create_project(env, "r1", node_id=node.node_id, cwd="/etc").status_code == 422


def test_should_return_422_when_node_never_reported_work_dirs(env: Env) -> None:
    node = env.enroll("n1")
    with env.live(node):
        pass
    response = create_project(env, "r1", node_id=node.node_id, cwd=f"{WORK_DIR}/r1")
    assert response.status_code == 422
    assert "work_dirs" in response.json()["detail"]


def test_should_return_404_when_binding_unknown_node(env: Env) -> None:
    assert create_project(env, "r1", node_id=99, cwd=f"{WORK_DIR}/r1").status_code == 404


def test_should_return_409_when_binding_revoked_node(env: Env) -> None:
    node = env.enroll("n1")
    with env.live(node, work_dirs=[WORK_DIR]):
        pass
    env.client.post(f"/api/open-workd/machines/{node.node_id}/revoke", headers=ADMIN)
    assert create_project(
        env, "r1", node_id=node.node_id, cwd=f"{WORK_DIR}/r1").status_code == 409


# ------------------------------------------------------------ 迁移 e023
def alembic_cfg(db: Path, monkeypatch: pytest.MonkeyPatch) -> Config:
    monkeypatch.setenv("OGW_DB_PATH", str(db))
    cfg = Config(str(SERVER_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(SERVER_ROOT / "migrations"))
    return cfg


def seed_e020_schema(db: Path) -> None:
    conn = sqlite3.connect(db)
    conn.executescript(
        """
        CREATE TABLE open_workd_node (id INTEGER PRIMARY KEY, name VARCHAR(128) NOT NULL UNIQUE,
          public_key VARCHAR(64) NOT NULL, state VARCHAR(16) NOT NULL,
          open_workd_version VARCHAR(64),
          os VARCHAR(64), arch VARCHAR(64), node_runtime VARCHAR(64), last_heartbeat_at DATETIME,
          created_at DATETIME NOT NULL, revoked_at DATETIME);
        CREATE TABLE project (id INTEGER PRIMARY KEY AUTOINCREMENT, sender VARCHAR(64) NOT NULL,
          name VARCHAR(32) NOT NULL, cwd VARCHAR(256) NOT NULL, executor VARCHAR(16) NOT NULL,
          current_session_id INTEGER, langfuse_project_id VARCHAR(64),
          observability_enabled INTEGER NOT NULL DEFAULT 0, created_at DATETIME NOT NULL,
          UNIQUE (sender, name));
        INSERT INTO project (sender, name, cwd, executor, created_at)
          VALUES ('u', 'old', '/w/p1', 'local', '2026-01-01');
        INSERT INTO open_workd_node (name, public_key, state, created_at)
          VALUES ('n', 'k', 'running', '2026-01-01');
        """
    )
    conn.commit()
    conn.close()


def test_should_add_columns_and_keep_existing_rows_when_upgrading_to_e021(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = tmp_path / "m.sqlite"
    seed_e020_schema(db)
    cfg = alembic_cfg(db, monkeypatch)
    command.stamp(cfg, "e022")
    command.upgrade(cfg, "head")
    conn = sqlite3.connect(db)
    node = conn.execute(
        "SELECT label, model_source, work_dirs_json FROM open_workd_node").fetchone()
    project = conn.execute("SELECT name, node_id FROM project").fetchone()
    foreign_keys = conn.execute("PRAGMA foreign_key_list(project)").fetchall()
    conn.close()
    assert node == ("remote", "gateway", None)
    assert project == ("old", None)
    assert [row[2] for row in foreign_keys] == ["open_workd_node"]


def test_should_drop_added_columns_when_downgrading_from_e021(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = tmp_path / "m.sqlite"
    seed_e020_schema(db)
    cfg = alembic_cfg(db, monkeypatch)
    command.stamp(cfg, "e022")
    command.upgrade(cfg, "e023")
    command.downgrade(cfg, "e022")
    inspector = sa.inspect(sa.create_engine(f"sqlite:///{db}"))
    assert "node_id" not in {c["name"] for c in inspector.get_columns("project")}
    assert "label" not in {c["name"] for c in inspector.get_columns("open_workd_node")}


def test_should_downgrade_without_error_when_db_was_built_by_create_all(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = tmp_path / "fresh.sqlite"
    engine = make_engine(f"sqlite:///{db}")
    SqliteOpenWorkdStore(engine)
    SqliteProjectStore(engine, work_root=tmp_path / "work")
    cfg = alembic_cfg(db, monkeypatch)
    command.stamp(cfg, "head")
    command.downgrade(cfg, "e022")
    inspector = sa.inspect(sa.create_engine(f"sqlite:///{db}"))
    assert "node_id" not in {c["name"] for c in inspector.get_columns("project")}


def test_should_add_node_id_and_keep_main_branch_project_columns_when_upgrading(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """合并云端主干后的真实升级路径:库停在 e022(本分支 open_workd 三表已有),
    project 表是主干 e020/e021 之后的形态(slug 必填唯一、tenant_id、owner_user_id、sender 可空)。
    e023 给 project 加 node_id 要重建表,不能丢 slug、租户列和唯一索引。"""
    db = tmp_path / "merged.sqlite"
    conn = sqlite3.connect(db)
    conn.executescript(
        """
        CREATE TABLE open_workd_node (id INTEGER PRIMARY KEY, name VARCHAR(128) NOT NULL UNIQUE,
          public_key VARCHAR(64) NOT NULL, state VARCHAR(16) NOT NULL,
          open_workd_version VARCHAR(64), os VARCHAR(64), arch VARCHAR(64),
          node_runtime VARCHAR(64), last_heartbeat_at DATETIME,
          created_at DATETIME NOT NULL, revoked_at DATETIME);
        CREATE TABLE project (id INTEGER PRIMARY KEY AUTOINCREMENT, sender VARCHAR(64),
          name VARCHAR(32) NOT NULL, cwd VARCHAR(256) NOT NULL, executor VARCHAR(16) NOT NULL,
          current_session_id INTEGER, langfuse_project_id VARCHAR(64),
          observability_enabled INTEGER NOT NULL DEFAULT 0, created_at DATETIME NOT NULL,
          tenant_id INTEGER, owner_user_id INTEGER, slug VARCHAR(48) NOT NULL,
          UNIQUE (sender, name));
        CREATE UNIQUE INDEX uq_project_slug ON project (slug);
        CREATE INDEX ix_project_tenant_id ON project (tenant_id);
        INSERT INTO project
          (sender, name, cwd, executor, created_at, tenant_id, owner_user_id, slug)
          VALUES ('u', '店铺', '/w/p1', 'local', '2026-01-01', 7, 3, 'shop');
        """
    )
    conn.commit()
    conn.close()
    cfg = alembic_cfg(db, monkeypatch)
    command.stamp(cfg, "e022")
    command.upgrade(cfg, "head")

    conn = sqlite3.connect(db)
    row = conn.execute(
        "SELECT slug, tenant_id, owner_user_id, node_id FROM project WHERE name='店铺'"
    ).fetchone()
    indexes = {r[1] for r in conn.execute("PRAGMA index_list(project)")}
    with pytest.raises(sqlite3.IntegrityError):  # slug 唯一性在重建表后仍然成立
        conn.execute(
            "INSERT INTO project (sender, name, cwd, executor, created_at, slug) "
            "VALUES ('x', 'y', '/w/p2', 'local', '2026-01-02', 'shop')"
        )
    conn.close()
    assert row == ("shop", 7, 3, None)
    assert {"uq_project_slug", "ix_project_tenant_id"} <= indexes


def test_should_not_invent_default_project_when_listing_projects_without_sender(env: Env) -> None:
    """Web 新建的项目不带微信 sender:列表不能因此凭空多出一个本地「默认」项目。"""
    response = env.client.post(
        "/api/projects", params={"slug": "shop", "name": "shop"}, headers=ADMIN
    )
    assert response.status_code == 200, response.text
    listed = get(env, "/api/projects")
    assert [p["name"] for p in listed] == ["shop"]


def test_should_group_senderless_projects_together_without_seeding_default(tmp_path: Path) -> None:
    """sender 为空(Web 新建)存成 NULL:按空 sender 取项目要能取到,不能为它另建「默认」。"""
    from infrastructure.repositories import SqliteProjectStore

    engine = make_engine(f"sqlite:///{tmp_path}/s.db")
    store = SqliteProjectStore(engine, work_root=tmp_path / "work")
    created = store.create("", "shop", slug="shop")
    assert [p.id for p in store.projects_of("")] == [created.id]
    assert store.ensure_default("").id == created.id
    assert [p.name for p in store.list_all()] == ["shop"]
