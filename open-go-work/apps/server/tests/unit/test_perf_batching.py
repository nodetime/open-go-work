"""性能回归:列表类接口的查询次数必须与项目数无关(N+1 的反面)。"""
from __future__ import annotations

from pathlib import Path

from sqlalchemy import event

from infrastructure.db import make_engine
from infrastructure.repositories import (
    SqliteProjectStore,
    SqliteSessionStore,
    SqliteSkillPackStore,
)


def build(tmp_path: Path, n: int):
    engine = make_engine(f"sqlite:///{tmp_path}/p.db")
    projects = SqliteProjectStore(engine, work_root=tmp_path / "w")
    sessions = SqliteSessionStore(engine)
    packs = SqliteSkillPackStore(engine)
    created = [
        projects.create("", f"p{i}", slug=f"p-{i}-x", tenant_id=1, owner_user_id=1)
        for i in range(n)
    ]
    return engine, projects, sessions, packs, created


def count_queries(engine, fn) -> int:
    counter = [0]

    def hook(*_a: object, **_k: object) -> None:
        counter[0] += 1

    event.listen(engine, "before_cursor_execute", hook)
    try:
        fn()
    finally:
        event.remove(engine, "before_cursor_execute", hook)
    return counter[0]


def test_should_count_packs_per_project_in_one_query(tmp_path: Path) -> None:
    engine, _, _, packs, created = build(tmp_path, 30)
    packs.upsert_pack("alpha", "A")
    packs.upsert_pack("beta", "B")
    packs.grant(created[0].id, "alpha")
    packs.grant(created[0].id, "beta")
    packs.grant(created[1].id, "alpha")
    ids = [p.id for p in created]
    assert count_queries(engine, lambda: packs.pack_counts(ids)) <= 1
    assert packs.pack_counts(ids) == {created[0].id: 2, created[1].id: 1}  # 没有包的项目不出现


def test_should_find_projects_with_a_current_session_in_one_query(tmp_path: Path) -> None:
    engine, _, sessions, _, created = build(tmp_path, 30)
    chat = sessions.create(created[0].id, "t")
    sessions.set_current(created[0].id, chat.id)
    ids = [p.id for p in created]
    assert count_queries(engine, lambda: sessions.projects_with_current_session(ids)) <= 1
    assert sessions.projects_with_current_session(ids) == {created[0].id}


def test_should_pick_the_same_nearest_mark_as_brute_force() -> None:
    import random

    from api.routes import _nearest_mark

    rng = random.Random(7)
    marks = sorted((rng.uniform(0, 10_000), i) for i in range(300))
    times = [m[0] for m in marks]
    for _ in range(500):
        t = rng.uniform(-300, 10_300)
        brute = min(
            ((abs(ts - t), m) for ts, m in marks if abs(ts - t) <= 180),
            key=lambda x: x[0], default=None,
        )
        found = _nearest_mark(marks, times, t, 180)
        assert (found is None) == (brute is None)
        if brute is not None:
            assert found == brute[1]


def test_should_return_none_when_no_mark_is_inside_the_window() -> None:
    from api.routes import _nearest_mark

    assert _nearest_mark([], [], 5.0, 180) is None
    assert _nearest_mark([(1000.0, "x")], [1000.0], 5.0, 180) is None


def test_should_reuse_the_project_snapshot_within_ttl_and_refresh_after() -> None:
    from types import SimpleNamespace

    import api.routes as routes

    calls = [0]

    class Projects:
        def list_all(self) -> list[str]:
            calls[0] += 1
            return ["p"]

    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(projects=Projects())))
    clock = [100.0]
    first = routes._projects_snapshot(request, now=lambda: clock[0])  # type: ignore[arg-type]
    second = routes._projects_snapshot(request, now=lambda: clock[0] + 1)  # type: ignore[arg-type]
    assert first == second == ["p"] and calls[0] == 1  # 一屏几十张图,只扫一次项目表
    routes._projects_snapshot(  # type: ignore[arg-type]
        request, now=lambda: clock[0] + routes.PROJECT_SNAPSHOT_TTL_SEC + 1)
    assert calls[0] == 2


def test_should_resolve_a_scoped_sender_default_with_a_single_query(tmp_path: Path) -> None:
    engine, projects, _, _, _ = build(tmp_path, 0)
    projects.bind_endpoint("feishu:oc_1", "feishu", tenant_id=1, owner_user_id=1)
    first = projects.ensure_default("feishu:oc_1")  # 首次:建默认项目并落指针
    queries = count_queries(engine, lambda: projects.ensure_default("feishu:oc_1"))
    assert queries <= 1  # 热路径:每条 IM 消息都走,只允许一条 JOIN
    assert projects.ensure_default("feishu:oc_1").id == first.id


def test_should_pick_up_an_owner_change_despite_the_scope_cache(tmp_path: Path) -> None:
    _, projects, _, _, _ = build(tmp_path, 0)
    projects.bind_endpoint("feishu:oc_1", "feishu", tenant_id=1, owner_user_id=1)
    a = projects.ensure_default("feishu:oc_1")
    projects.bind_endpoint("feishu:oc_1", "feishu", tenant_id=2, owner_user_id=2)  # 换绑
    b = projects.ensure_default("feishu:oc_1")
    assert a.id != b.id  # 缓存必须随 bind_endpoint 更新,不能还按旧所有者解析


def test_should_not_create_projects_or_pointers_when_listing_projects(tmp_path: Path) -> None:
    """GET /api/projects 必须只读:此前每个 sender 调 ensure_default,会顺手建项目、写指针。"""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from api.routes import router
    from config import Settings

    _, projects, sessions, packs, _ = build(tmp_path, 0)
    # 端点已登记、名下有项目,但还没有「默认」项目和当前指针:旧实现的列表会在这里顺手建默认并写指针
    projects.create("feishu:oc_1", "业务", slug="biz-x", tenant_id=1, owner_user_id=1)
    projects.bind_endpoint("feishu:oc_1", "feishu", tenant_id=1, owner_user_id=1)
    app = FastAPI()
    app.include_router(router)
    app.state.settings = Settings(_env_file=None, admin_key="k")
    app.state.projects, app.state.sessions, app.state.skill_packs = projects, sessions, packs
    before = len(projects.list_all())
    with TestClient(app) as client:
        for _ in range(3):
            assert client.get("/api/projects", headers={"x-admin-key": "k"}).status_code == 200
    assert len(projects.list_all()) == before and projects.current_pointers() == {}
