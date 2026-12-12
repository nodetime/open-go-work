"""P0:有所有者的 IM 端点按所有者共用项目,不再每个 sender 新建「默认」。
无所有者的 sender 保持旧行为。"""

from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa

from infrastructure.db import make_engine
from infrastructure.repositories import SqliteProjectStore


def make_store(tmp_path: Path) -> tuple[SqliteProjectStore, sa.Engine]:
    engine = make_engine(f"sqlite:///{tmp_path}/o.db")
    return SqliteProjectStore(engine, work_root=tmp_path / "w"), engine


def count_projects(engine: sa.Engine) -> int:
    with engine.connect() as c:
        return int(c.execute(sa.text("SELECT COUNT(*) FROM project")).scalar_one())


def test_should_share_one_default_project_across_im_senders_of_the_same_owner(
    tmp_path: Path,
) -> None:
    store, engine = make_store(tmp_path)
    for sender, channel in (
        ("feishu:oc_1", "feishu"),
        ("feishu:oc_2", "feishu"),
        ("dingtalk:g:c1", "dingtalk"),
    ):
        store.bind_endpoint(sender, channel, tenant_id=1, owner_user_id=1)
    ids = {store.ensure_default(s).id for s in ("feishu:oc_1", "feishu:oc_2", "dingtalk:g:c1")}
    assert len(ids) == 1 and count_projects(engine) == 1


def test_should_create_the_shared_default_with_owner_attribution(tmp_path: Path) -> None:
    store, engine = make_store(tmp_path)
    store.bind_endpoint("feishu:oc_1", "feishu", tenant_id=3, owner_user_id=9)
    store.ensure_default("feishu:oc_1")
    with engine.connect() as c:
        row = c.execute(sa.text("SELECT name, tenant_id, owner_user_id FROM project")).one()
    assert tuple(row) == ("默认", 3, 9)


def test_should_reuse_an_existing_default_of_the_owner_instead_of_creating_one(
    tmp_path: Path,
) -> None:
    store, engine = make_store(tmp_path)
    existing = store.create("", "默认", slug="main", tenant_id=1, owner_user_id=1)
    store.bind_endpoint("dingtalk:u:s1", "dingtalk", tenant_id=1, owner_user_id=1)
    assert store.ensure_default("dingtalk:u:s1").id == existing.id
    assert count_projects(engine) == 1


def test_should_keep_owners_isolated(tmp_path: Path) -> None:
    store, _ = make_store(tmp_path)
    store.bind_endpoint("feishu:oc_a", "feishu", tenant_id=1, owner_user_id=1)
    store.bind_endpoint("feishu:oc_b", "feishu", tenant_id=2, owner_user_id=2)
    a, b = store.ensure_default("feishu:oc_a"), store.ensure_default("feishu:oc_b")
    assert a.id != b.id
    assert [p.id for p in store.projects_of("feishu:oc_a")] == [a.id]
    assert store.set_current("feishu:oc_a", b.id) is False


def test_should_list_and_switch_across_all_projects_of_the_owner(tmp_path: Path) -> None:
    store, _ = make_store(tmp_path)
    web = store.create("", "官网", slug="site", tenant_id=1, owner_user_id=1)
    store.bind_endpoint("dingtalk:g:c1", "dingtalk", tenant_id=1, owner_user_id=1)
    default = store.ensure_default("dingtalk:g:c1")
    assert {p.id for p in store.projects_of("dingtalk:g:c1")} == {web.id, default.id}
    assert store.set_current("dingtalk:g:c1", web.id) is True
    assert store.ensure_default("dingtalk:g:c1").id == web.id
    assert store.find_by_name("dingtalk:g:c1", "官网").id == web.id  # type: ignore[union-attr]


def test_should_let_each_endpoint_follow_its_own_current_project(tmp_path: Path) -> None:
    store, _ = make_store(tmp_path)
    web = store.create("", "官网", slug="site", tenant_id=1, owner_user_id=1)
    for sender, channel in (("feishu:oc_1", "feishu"), ("dingtalk:u:s1", "dingtalk")):
        store.bind_endpoint(sender, channel, tenant_id=1, owner_user_id=1)
    store.ensure_default("feishu:oc_1")
    store.set_current("feishu:oc_1", web.id)
    assert store.ensure_default("feishu:oc_1").id == web.id
    assert store.ensure_default("dingtalk:u:s1").id != web.id  # 另一端点不被带走


def test_should_keep_a_valid_existing_pointer_when_an_old_endpoint_gets_bound(
    tmp_path: Path,
) -> None:
    store, _ = make_store(tmp_path)
    legacy = store.ensure_default("feishu:oc_old")  # 绑定前建出的旧默认项目(无归属)
    store.assign_unowned("feishu:oc_old", 1, 1)
    store.bind_endpoint("feishu:oc_old", "feishu", tenant_id=1, owner_user_id=1)
    assert store.ensure_default("feishu:oc_old").id == legacy.id


def test_should_keep_legacy_behavior_for_senders_without_an_owner(tmp_path: Path) -> None:
    store, engine = make_store(tmp_path)
    a, b = store.ensure_default("wxid_a"), store.ensure_default("wxid_b")
    assert a.id != b.id and count_projects(engine) == 2
    store.bind_endpoint(
        "feishu:oc_x", "feishu", tenant_id=None, owner_user_id=None
    )  # 无所有者 = 不入范围
    c, d = store.ensure_default("feishu:oc_x"), store.ensure_default("feishu:oc_y")
    assert c.id != d.id


def test_should_upsert_endpoint_and_update_owner(tmp_path: Path) -> None:
    store, engine = make_store(tmp_path)
    store.bind_endpoint("feishu:oc_1", "feishu", tenant_id=1, owner_user_id=1)
    store.bind_endpoint("feishu:oc_1", "feishu", tenant_id=2, owner_user_id=5)
    with engine.connect() as c:
        rows = c.execute(
            sa.text("SELECT sender, channel, tenant_id, owner_user_id FROM im_endpoint")
        ).all()
    assert [tuple(r) for r in rows] == [("feishu:oc_1", "feishu", 2, 5)]


def test_should_backfill_endpoints_of_existing_im_senders_from_their_project_owner(
    tmp_path: Path,
) -> None:
    store, engine = make_store(tmp_path)
    for sender in ("feishu:oc_1", "dingtalk:g:c1", "wxid_a"):
        store.ensure_default(sender)
        store.assign_unowned(sender, 1, 1)
    assert store.backfill_endpoints() == 2  # 微信 sender 不回填:保持按 sender 隔离
    assert store.backfill_endpoints() == 0  # 幂等
    with engine.connect() as c:
        rows = c.execute(sa.text("SELECT sender, channel FROM im_endpoint ORDER BY sender")).all()
    assert [tuple(r) for r in rows] == [("dingtalk:g:c1", "dingtalk"), ("feishu:oc_1", "feishu")]
    assert store.set_current("feishu:oc_1", store.ensure_default("dingtalk:g:c1").id) is True


def test_should_expose_all_pointers_in_one_read_only_query(tmp_path: Path) -> None:
    store, engine = make_store(tmp_path)
    store.bind_endpoint("feishu:oc_1", "feishu", tenant_id=1, owner_user_id=1)
    assert store.current_pointers() == {}  # 只读:不会因为查询而新建项目或写指针
    assert count_projects(engine) == 0
    default = store.ensure_default("feishu:oc_1")
    assert store.current_pointers() == {"feishu:oc_1": default.id}


def test_should_report_the_most_recently_bound_im_sender(tmp_path: Path) -> None:
    store, _ = make_store(tmp_path)
    assert store.latest_im_sender() is None
    store.bind_endpoint("feishu:oc_1", "feishu", tenant_id=1, owner_user_id=1)
    store.bind_endpoint("dingtalk:g:c1", "dingtalk", tenant_id=1, owner_user_id=1)
    assert store.latest_im_sender() == "dingtalk:g:c1"
    store.bind_endpoint("feishu:oc_1", "feishu", tenant_id=1, owner_user_id=1)  # 重新绑定刷新时间
    assert store.latest_im_sender() == "feishu:oc_1"


def test_should_create_a_single_shared_default_under_concurrent_first_messages(
    tmp_path: Path,
) -> None:
    import threading

    store, engine = make_store(tmp_path)
    senders = [f"feishu:oc_{i}" for i in range(12)]
    for sender in senders:
        store.bind_endpoint(sender, "feishu", tenant_id=1, owner_user_id=1)
    barrier = threading.Barrier(len(senders))
    ids: list[int] = []

    def first_message(sender: str) -> None:
        barrier.wait()  # 同时到达:最容易各建一个默认项目的时刻
        ids.append(store.ensure_default(sender).id)

    threads = [threading.Thread(target=first_message, args=(s,)) for s in senders]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(set(ids)) == 1 and count_projects(engine) == 1
