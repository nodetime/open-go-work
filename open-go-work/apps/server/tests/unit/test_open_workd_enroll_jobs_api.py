"""一键接入的 HTTP 接口、ssh_target 的存储与迁移 e024、BundleStore。"""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from alembic import command
from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_open_workd_enroll_jobs import FakeConnector, FakeHost, Stage, _make_dist
from test_open_workd_machines import alembic_cfg, seed_e020_schema
from test_open_workd_server import ADMIN, Env, FakeClock, FakeMonotonic

from api.routes import router as api_router
from config import Settings
from infrastructure.db import make_engine
from infrastructure.repositories import (
    SqliteProjectStore,
    SqliteSessionStore,
    SqliteSkillPackStore,
)
from modules.open_workd import OpenWorkdService, SqliteOpenWorkdStore, open_workd_router
from modules.open_workd.application.enroll_job_service import EnrollJobService
from modules.open_workd.domain.enroll_job import BundleMissing
from modules.open_workd.domain.node import SshTargetInfo
from modules.open_workd.infrastructure.bundle_store import BundleStore

JOBS = "/api/open-workd/enroll-jobs"


def body(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "name": "box-1",
        "label": "remote",
        "work_dir": "~/workspace",
        "server_url": "https://ogw.example.com",
        "ssh": {
            "host": "203.0.113.9",
            "port": 22,
            "user": "root",
            "auth": {"method": "password", "password": "s3cret-pw"},
        },
    }
    payload.update(overrides)
    return payload


class Rig:
    def __init__(
        self,
        client: TestClient,
        host: FakeHost,
        connector: FakeConnector,
        jobs: EnrollJobService,
        env: Env,
    ) -> None:
        self.client, self.host, self.connector, self.jobs, self.env = (
            client,
            host,
            connector,
            jobs,
            env,
        )

    def post(
        self, payload: dict[str, Any] | None = None, *, headers: dict[str, str] | None = ADMIN
    ):
        return self.client.post(JOBS, json=payload or body(), headers=headers)

    def wait_state(self, job_id: str, states: set[str]) -> dict[str, Any]:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            response = self.client.get(f"{JOBS}/{job_id}", headers=ADMIN)
            assert response.status_code == 200, response.text
            if response.json()["state"] in states:
                return dict(response.json())
            time.sleep(0.02)
        raise AssertionError("job did not reach " + str(states))


@pytest.fixture()
def rig(tmp_path: Path) -> Iterator[Rig]:
    engine = make_engine(f"sqlite:///{tmp_path}/t.db")
    clock = FakeClock()
    service = OpenWorkdService(SqliteOpenWorkdStore(engine), clock=clock, server_name="ogw-host")
    host, connector = FakeHost(), FakeConnector()
    jobs = EnrollJobService(
        host,
        connector,
        BundleStore(_make_dist(tmp_path / "dist")),
        poll_interval=0.01,
        online_timeout=0.3,
        max_concurrent=1,
    )
    app = FastAPI()
    app.include_router(open_workd_router)
    app.include_router(api_router)
    app.state.settings = Settings(_env_file=None, admin_key="k")
    app.state.open_workd = service
    app.state.enroll_jobs = jobs
    app.state.projects = SqliteProjectStore(engine, work_root=tmp_path / "work")
    app.state.sessions = SqliteSessionStore(engine)
    app.state.skill_packs = SqliteSkillPackStore(engine)
    with TestClient(app) as client:
        yield Rig(
            client, host, connector, jobs, Env(client, service, engine, clock, FakeMonotonic())
        )


# --- 鉴权与校验 ---


@pytest.mark.parametrize("method", ["post", "get"])
def test_should_return_401_when_admin_key_missing(rig: Rig, method: str) -> None:
    url = JOBS if method == "post" else f"{JOBS}/whatever"
    response = getattr(rig.client, method)(url, **({"json": body()} if method == "post" else {}))
    assert response.status_code == 401


@pytest.mark.parametrize(
    "payload",
    [
        body(ssh={"host": "h", "user": "u", "auth": {"method": "password"}}),
        body(ssh={"host": "h", "user": "u", "auth": {"method": "key"}}),
        body(name="bad name!"),
        body(server_url="ftp://x"),
        body(
            ssh={
                "host": "h",
                "port": 70000,
                "user": "u",
                "auth": {"method": "password", "password": "p"},
            }
        ),
    ],
    ids=["password-missing", "key-missing", "bad-name", "bad-server-url", "bad-port"],
)
def test_should_return_422_when_request_invalid(rig: Rig, payload: dict[str, Any]) -> None:
    assert rig.post(payload).status_code == 422


# --- 任务生命周期 ---


def test_should_accept_job_and_report_progress_until_done(rig: Rig) -> None:
    response = rig.post()
    assert response.status_code == 200
    final = rig.wait_state(response.json()["job_id"], {"done", "failed"})
    assert final["state"] == "done" and final["node_id"] == 7 and final["error"] is None
    assert final["step"] == "done"
    assert final["assessment"]["verdict"] == "ready"
    assert [line["seq"] for line in final["log"]] == sorted(line["seq"] for line in final["log"])
    assert any("OGW-ENROLLED" in line["text"] for line in final["log"])


def test_should_never_echo_credentials_or_token_in_responses(rig: Rig) -> None:
    created = rig.post()
    final = rig.wait_state(created.json()["job_id"], {"done"})
    text = created.text + json.dumps(final)
    assert "s3cret-pw" not in text and "owt_secret" not in text


def test_should_return_failed_state_with_error_code_when_stage_fails(rig: Rig) -> None:
    rig.connector.stages["check"] = Stage(["系统: Darwin"], code=4)
    final = rig.wait_state(rig.post().json()["job_id"], {"failed"})
    assert final["error"]["code"] == "unsupported_platform"


def test_should_return_409_name_taken_when_node_exists(rig: Rig) -> None:
    rig.host.names.add("box-1")
    response = rig.post()
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "name_taken"


def test_should_return_409_too_many_jobs_when_limit_reached(rig: Rig) -> None:
    rig.host.online_after_polls = 10**9
    first = rig.post()
    assert first.status_code == 200
    second = rig.post(body(name="box-2"))
    assert second.status_code == 409
    assert second.json()["detail"]["code"] == "too_many_jobs"
    rig.client.post(f"{JOBS}/{first.json()['job_id']}/cancel", headers=ADMIN)


def test_should_return_503_bundle_missing_when_dist_not_built(rig: Rig, tmp_path: Path) -> None:
    rig.client.app.state.enroll_jobs = EnrollJobService(  # type: ignore[attr-defined]
        rig.host,
        rig.connector,
        BundleStore(tmp_path / "nothing-here"),
    )
    response = rig.post()
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "bundle_missing"


def test_should_return_404_when_job_unknown(rig: Rig) -> None:
    assert rig.client.get(f"{JOBS}/nope", headers=ADMIN).status_code == 404
    assert rig.client.post(f"{JOBS}/nope/cancel", headers=ADMIN).status_code == 404


def test_should_cancel_running_job_via_api(rig: Rig) -> None:
    rig.host.online_after_polls = 10**9
    job_id = rig.post().json()["job_id"]
    rig.wait_state(job_id, {"waiting_online"})
    response = rig.client.post(f"{JOBS}/{job_id}/cancel", headers=ADMIN)
    assert response.status_code == 200 and response.json() == {"cancelled": True}
    assert rig.wait_state(job_id, {"cancelled"})["state"] == "cancelled"


# --- ssh_target:存储与机器视图 ---


def test_should_roundtrip_ssh_target_without_secrets(rig: Rig) -> None:
    node = rig.env.enroll("n1")
    target = SshTargetInfo(host="203.0.113.9", port=2222, user="root", auth="key", key_path="/k/id")
    rig.env.service.record_ssh_target(node.node_id, target)
    record = SqliteOpenWorkdStore(rig.env.engine).get_node(node.node_id)
    assert record is not None and record.ssh_target == target
    with rig.env.engine.connect() as connection:
        raw = connection.execute(
            sa.text("select ssh_target_json from open_workd_node")
        ).scalar_one()
    assert set(json.loads(raw)) == {"host", "port", "user", "auth", "key_path"}


def test_should_expose_ssh_target_in_machine_list_and_detail(rig: Rig) -> None:
    node = rig.env.enroll("n1")
    rig.env.service.record_ssh_target(
        node.node_id,
        SshTargetInfo("203.0.113.9", 22, "root", "password", None),
    )
    listed = rig.client.get("/api/open-workd/machines", headers=ADMIN).json()
    row = next(item for item in listed if item["id"] == str(node.node_id))
    expected = {
        "host": "203.0.113.9",
        "port": 22,
        "user": "root",
        "auth": "password",
        "key_path": None,
    }
    assert row["ssh_target"] == expected
    detail = rig.client.get(f"/api/open-workd/machines/{node.node_id}", headers=ADMIN).json()
    assert detail["ssh_target"] == expected
    server_row = next(item for item in listed if item["id"] == "server")
    assert server_row["ssh_target"] is None


def test_should_report_node_online_false_when_node_unknown_or_offline(rig: Rig) -> None:
    node = rig.env.enroll("n1")
    assert rig.env.service.node_online(node.node_id) is False
    assert rig.env.service.node_online(99999) is False
    assert rig.env.service.has_node_named("n1") is True
    assert rig.env.service.has_node_named("ghost") is False


# --- 迁移 e024 ---


def test_should_add_ssh_target_column_and_keep_rows_when_upgrading_to_e022(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = tmp_path / "m.sqlite"
    seed_e020_schema(db)
    cfg = alembic_cfg(db, monkeypatch)
    command.stamp(cfg, "e022")
    command.upgrade(cfg, "head")
    inspector = sa.inspect(sa.create_engine(f"sqlite:///{db}"))
    assert "ssh_target_json" in {c["name"] for c in inspector.get_columns("open_workd_node")}
    with sa.create_engine(f"sqlite:///{db}").connect() as connection:
        assert connection.execute(
            sa.text("select name, ssh_target_json from open_workd_node")
        ).one() == ("n", None)


def test_should_upgrade_without_error_when_db_was_built_by_create_all(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = tmp_path / "fresh.sqlite"
    engine = make_engine(f"sqlite:///{db}")
    SqliteOpenWorkdStore(engine)
    SqliteProjectStore(engine, work_root=tmp_path / "work")
    cfg = alembic_cfg(db, monkeypatch)
    command.stamp(cfg, "e023")
    command.upgrade(cfg, "head")  # 列已由 create_all 建出,迁移必须是幂等的


def test_should_drop_column_when_downgrading_from_e022(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = tmp_path / "m.sqlite"
    seed_e020_schema(db)
    cfg = alembic_cfg(db, monkeypatch)
    command.stamp(cfg, "e022")
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "e023")
    inspector = sa.inspect(sa.create_engine(f"sqlite:///{db}"))
    assert "ssh_target_json" not in {c["name"] for c in inspector.get_columns("open_workd_node")}


# --- BundleStore ---


def test_should_raise_bundle_missing_when_manifest_absent(tmp_path: Path) -> None:
    with pytest.raises(BundleMissing):
        BundleStore(tmp_path / "empty").manifest()


def test_should_raise_bundle_missing_when_tarball_deleted(tmp_path: Path) -> None:
    dist = _make_dist(tmp_path / "dist")
    (dist / "open-workd-node.tar.gz").unlink()
    with pytest.raises(BundleMissing):
        BundleStore(dist).manifest()


def test_should_read_manifest_and_files_when_dist_complete(tmp_path: Path) -> None:
    store = BundleStore(_make_dist(tmp_path / "dist"))
    manifest = store.manifest()
    assert (manifest.version, manifest.commit, manifest.platform) == (
        "0.1.0",
        "abc1234",
        "linux-x64",
    )
    assert manifest.dir_name == "0.1.0-abc1234"
    assert len(store.bundle_bytes()) == manifest.size
    assert b"main" in store.bootstrap_script()


def test_should_resume_only_when_node_is_offline_and_ssh_target_matches(rig: Rig) -> None:
    node = rig.env.enroll("n1")
    service = rig.env.service
    service.record_ssh_target(
        node.node_id, SshTargetInfo("203.0.113.9", 22, "root", "password", None)
    )
    assert service.can_resume("n1", "203.0.113.9", 22, "root") is True
    assert service.can_resume("n1", "203.0.113.10", 22, "root") is False  # 换了主机
    assert service.can_resume("n1", "203.0.113.9", 2222, "root") is False  # 换了端口
    assert service.can_resume("n1", "203.0.113.9", 22, "admin") is False  # 换了用户
    assert service.can_resume("ghost", "203.0.113.9", 22, "root") is False  # 没有这个节点


def test_should_not_resume_when_node_was_enrolled_by_hand_without_ssh_target(rig: Rig) -> None:
    rig.env.enroll("n1")
    assert rig.env.service.can_resume("n1", "203.0.113.9", 22, "root") is False


def test_should_accept_reinstall_flag_in_request_body(rig: Rig) -> None:
    rig.host.names.add("box-1")
    rig.host.replaceable.add("box-1")
    response = rig.post({**body(), "reinstall": True})
    assert response.status_code == 200
    final = rig.wait_state(response.json()["job_id"], {"done", "failed"})
    assert final["state"] == "done" and rig.host.revoked == ["box-1"]


def test_should_return_409_when_reinstall_targets_node_from_other_machine(rig: Rig) -> None:
    rig.host.names.add("box-1")
    response = rig.post({**body(), "reinstall": True})
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "name_taken"


def test_should_replace_regardless_of_online_state_when_ssh_target_matches(rig: Rig) -> None:
    node = rig.env.enroll("n1")
    service = rig.env.service
    service.record_ssh_target(node.node_id, SshTargetInfo("203.0.113.9", 22, "root", "key", "/k"))
    assert service.can_replace("n1", "203.0.113.9", 22, "root") is True
    assert service.can_replace("n1", "203.0.113.10", 22, "root") is False
    assert service.can_replace("ghost", "203.0.113.9", 22, "root") is False


async def test_should_revoke_node_by_name_and_free_the_name(rig: Rig) -> None:
    node = rig.env.enroll("n1")
    await rig.env.service.revoke_for_reinstall("n1")
    assert rig.env.service.has_node_named("n1") is False
    await rig.env.service.revoke_for_reinstall("n1")  # 幂等:已吊销/不存在都不报错
    record = SqliteOpenWorkdStore(rig.env.engine).get_node(node.node_id)
    assert record is not None and record.revoked_at is not None


def test_should_list_revoked_node_ids_with_same_ssh_target_only(rig: Rig) -> None:
    first = rig.env.enroll("n1")
    second = rig.env.enroll("n2")
    service = rig.env.service
    service.record_ssh_target(
        first.node_id, SshTargetInfo("203.0.113.9", 22, "root", "password", None)
    )
    service.record_ssh_target(
        second.node_id, SshTargetInfo("203.0.113.77", 22, "root", "password", None)
    )
    SqliteOpenWorkdStore(rig.env.engine).mark_revoked(first.node_id, rig.env.clock())
    assert service.revoked_node_ids_at("203.0.113.9", 22, "root") == [first.node_id]
    assert service.revoked_node_ids_at("203.0.113.77", 22, "root") == []  # 未吊销的不算
