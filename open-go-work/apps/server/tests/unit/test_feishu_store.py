"""飞书绑定仓储:单机器人语义(一期),凭证入库、策略可改、解绑清空。"""

from __future__ import annotations

from pathlib import Path

import pytest

from infrastructure.db import make_engine
from modules.feishu.domain.policy import GroupScope
from modules.feishu.infrastructure.store import SqliteFeishuStore


@pytest.fixture()
def store(tmp_path: Path) -> SqliteFeishuStore:
    return SqliteFeishuStore(make_engine(f"sqlite:///{tmp_path}/f.db"))


def test_should_start_unbound(store: SqliteFeishuStore) -> None:
    assert store.get() is None


def test_should_save_binding_with_defaults_open_to_everyone(store: SqliteFeishuStore) -> None:
    b = store.save(
        app_id="cli_1",
        app_secret="s3cret",
        brand="feishu",
        owner_open_id="ou_o",
        tenant_id=3,
        owner_user_id=9,
    )
    assert (b.app_id, b.app_secret, b.brand, b.owner_open_id) == (
        "cli_1",
        "s3cret",
        "feishu",
        "ou_o",
    )
    assert (b.tenant_id, b.owner_user_id) == (3, 9)
    assert b.group_scope is GroupScope.everyone  # 默认群内所有人可指挥
    assert b.allowlist == ()
    assert store.get() == b


def test_should_replace_existing_binding_when_rebinding(store: SqliteFeishuStore) -> None:
    store.save(
        app_id="cli_1",
        app_secret="a",
        brand="feishu",
        owner_open_id="ou_1",
        tenant_id=None,
        owner_user_id=None,
    )
    b = store.save(
        app_id="cli_2",
        app_secret="b",
        brand="lark",
        owner_open_id="ou_2",
        tenant_id=None,
        owner_user_id=None,
    )
    assert store.get() == b
    assert b.app_id == "cli_2"


def test_should_update_policy_and_dedupe_allowlist(store: SqliteFeishuStore) -> None:
    store.save(
        app_id="cli_1",
        app_secret="a",
        brand="feishu",
        owner_open_id="ou_1",
        tenant_id=None,
        owner_user_id=None,
    )
    b = store.update_policy(GroupScope.allowlist, ["ou_a", "ou_b", "ou_a", " ", ""])
    assert b is not None
    assert (b.group_scope, b.allowlist) == (GroupScope.allowlist, ("ou_a", "ou_b"))
    assert store.get() == b


def test_should_return_none_when_updating_policy_without_binding(store: SqliteFeishuStore) -> None:
    assert store.update_policy(GroupScope.everyone, []) is None


def test_should_remember_bot_open_id(store: SqliteFeishuStore) -> None:
    store.save(
        app_id="cli_1",
        app_secret="a",
        brand="feishu",
        owner_open_id="ou_1",
        tenant_id=None,
        owner_user_id=None,
    )
    store.set_bot_open_id("ou_bot")
    got = store.get()
    assert got is not None and got.bot_open_id == "ou_bot"


def test_should_delete_binding(store: SqliteFeishuStore) -> None:
    store.save(
        app_id="cli_1",
        app_secret="a",
        brand="feishu",
        owner_open_id="ou_1",
        tenant_id=None,
        owner_user_id=None,
    )
    assert store.delete() is True
    assert store.get() is None
    assert store.delete() is False
