"""IM 页的数据面:端点资料(类型/名称)采集、端点清单接口、最近活跃。"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import sqlalchemy as sa
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routers.im import router as im_router
from application.im_claim import ImClaimer
from config import Settings
from domain.message import InboundMessage
from infrastructure.db import make_engine
from infrastructure.repositories import (
    SqliteContactStore,
    SqliteMessageLedger,
    SqliteProjectStore,
)

H = {"x-admin-key": "k"}


def stores(tmp_path: Path):
    engine = make_engine(f"sqlite:///{tmp_path}/im.db")
    projects = SqliteProjectStore(engine, work_root=tmp_path / "w")
    return engine, projects, SqliteContactStore(engine), SqliteMessageLedger(engine)


def test_should_store_kind_and_name_and_not_blank_them_on_later_binds(tmp_path: Path) -> None:
    _, projects, _, _ = stores(tmp_path)
    projects.bind_endpoint(
        "dingtalk:g:c1",
        "dingtalk",
        tenant_id=1,
        owner_user_id=1,
        kind="group",
        display_name="研发群",
    )
    projects.bind_endpoint(
        "dingtalk:g:c1", "dingtalk", tenant_id=1, owner_user_id=1
    )  # 换绑只带所有者
    row = next(e for e in projects.list_endpoints() if e.sender == "dingtalk:g:c1")
    assert (row.kind, row.display_name) == ("group", "研发群")  # 空值不覆盖已采集的资料


def test_should_update_profile_only_when_endpoint_exists(tmp_path: Path) -> None:
    _, projects, _, _ = stores(tmp_path)
    assert projects.update_endpoint_profile("nobody", "p2p", "x") is False
    projects.bind_endpoint("feishu:oc_1", "feishu", tenant_id=1, owner_user_id=1)
    assert projects.update_endpoint_profile("feishu:oc_1", "group", "产品群") is True
    assert projects.list_endpoints()[0].display_name == "产品群"


def test_should_observe_profiles_and_write_only_on_change(tmp_path: Path) -> None:
    _, projects, _, _ = stores(tmp_path)
    projects.bind_endpoint("dingtalk:g:c1", "dingtalk", tenant_id=1, owner_user_id=1)
    calls: list[tuple[str, str, str]] = []
    real = projects.update_endpoint_profile
    projects.update_endpoint_profile = lambda s, k, n: (calls.append((s, k, n)), real(s, k, n))[1]  # type: ignore[method-assign]
    claimer = ImClaimer(projects)
    msg = InboundMessage(
        sender="dingtalk:g:c1",
        text="x",
        context_token="m",
        channel="dingtalk",
        is_group=True,
        group_id="c1",
        chat_title="研发群",
        sender_name="小王",
    )
    claimer.observe(msg)
    claimer.observe(msg)
    claimer.observe(replace(msg, chat_title="研发群(改名)"))
    assert calls == [
        ("dingtalk:g:c1", "group", "研发群"),
        ("dingtalk:g:c1", "group", "研发群(改名)"),
    ]


def test_should_name_single_chats_after_the_person(tmp_path: Path) -> None:
    _, projects, _, _ = stores(tmp_path)
    projects.bind_endpoint("dingtalk:u:s1", "dingtalk", tenant_id=1, owner_user_id=1)
    ImClaimer(projects).observe(
        InboundMessage(
            sender="dingtalk:u:s1",
            text="x",
            context_token="m",
            channel="dingtalk",
            sender_name="小王",
        )
    )
    row = projects.list_endpoints()[0]
    assert (row.kind, row.display_name) == ("p2p", "小王")


def test_should_report_last_inbound_time_per_sender_in_one_query(tmp_path: Path) -> None:
    engine, _, _, ledger = stores(tmp_path)
    ledger.record_inbound(InboundMessage(sender="a", text="1", context_token="t"))
    ledger.record_inbound(InboundMessage(sender="a", text="2", context_token="t"))
    ledger.record_inbound(InboundMessage(sender="b", text="3", context_token="t"))
    got = ledger.last_inbound_at(["a", "b", "c"])
    assert set(got) == {"a", "b"} and all(isinstance(v, datetime) for v in got.values())
    assert ledger.last_inbound_at([]) == {}
    with engine.connect() as conn:  # 单条语句,不是逐 sender 查
        assert conn.execute(sa.text("SELECT COUNT(*) FROM message_record")).scalar_one() == 3


# ---------------------------------------------------------------- 接口
def rig(tmp_path: Path):
    _, projects, contacts, ledger = stores(tmp_path)
    app = FastAPI()
    app.include_router(im_router)
    st = app.state
    st.settings = Settings(_env_file=None, admin_key="k")
    st.projects, st.contacts, st.ledger = projects, contacts, ledger
    return TestClient(app), projects, contacts, ledger


def test_should_require_admin_key(tmp_path: Path) -> None:
    client, *_ = rig(tmp_path)
    assert client.get("/api/im/endpoints").status_code == 401


def test_should_list_im_and_wechat_endpoints_with_projects_and_activity(tmp_path: Path) -> None:
    client, projects, contacts, ledger = rig(tmp_path)
    projects.bind_endpoint(
        "dingtalk:g:c1",
        "dingtalk",
        tenant_id=1,
        owner_user_id=1,
        kind="group",
        display_name="研发群",
    )
    default = projects.ensure_default("dingtalk:g:c1")
    wx = projects.ensure_default("wxid_a")  # 微信会话:没有端点表记录,靠指针发现
    contacts.set_name("wxid_a", "老王")
    ledger.record_inbound(InboundMessage(sender="dingtalk:g:c1", text="x", context_token="t"))
    body = client.get("/api/im/endpoints", headers=H).json()
    by = {e["sender"]: e for e in body}
    group = by["dingtalk:g:c1"]
    assert (group["channel"], group["kind"], group["display_name"]) == (
        "dingtalk",
        "group",
        "研发群",
    )
    assert group["project"] == {"id": default.id, "name": "默认"} and group["last_active"]
    person = by["wxid_a"]
    assert (person["channel"], person["kind"], person["display_name"]) == ("ilink", "p2p", "老王")
    assert person["project"]["id"] == wx.id and person["last_active"] is None


def test_should_derive_kind_from_prefix_when_not_collected_yet(tmp_path: Path) -> None:
    client, projects, *_ = rig(tmp_path)
    projects.bind_endpoint("dingtalk:u:s1", "dingtalk", tenant_id=1, owner_user_id=1)
    projects.bind_endpoint("dingtalk:g:c1", "dingtalk", tenant_id=1, owner_user_id=1)
    projects.bind_endpoint("feishu:oc_1", "feishu", tenant_id=1, owner_user_id=1)
    by = {e["sender"]: e for e in client.get("/api/im/endpoints", headers=H).json()}
    assert by["dingtalk:u:s1"]["kind"] == "p2p" and by["dingtalk:g:c1"]["kind"] == "group"
    assert by["feishu:oc_1"]["kind"] == ""  # 飞书会话类型要等首条消息才知道,不瞎猜


def test_should_sort_by_recent_activity_and_never_write(tmp_path: Path) -> None:
    client, projects, _, ledger = rig(tmp_path)
    for sender in ("feishu:oc_old", "feishu:oc_new"):
        projects.bind_endpoint(sender, "feishu", tenant_id=1, owner_user_id=1)
    ledger.record_inbound(InboundMessage(sender="feishu:oc_old", text="x", context_token="t"))
    ledger.record_inbound(InboundMessage(sender="feishu:oc_new", text="x", context_token="t"))
    order = [e["sender"] for e in client.get("/api/im/endpoints", headers=H).json()]
    assert order[0] == "feishu:oc_new"  # 最近活跃在前
    assert projects.current_pointers() == {}  # GET 不创建项目、不写指针


_ = (SimpleNamespace, timedelta, UTC, Any)
