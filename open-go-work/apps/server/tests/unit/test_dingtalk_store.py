"""钉钉绑定仓储:单机器人语义,凭证入库、策略可改、解绑清空。"""

from __future__ import annotations

from pathlib import Path

import pytest

from infrastructure.db import make_engine
from modules.dingtalk.domain.policy import GroupScope
from modules.dingtalk.infrastructure.store import SqliteDingtalkStore


@pytest.fixture()
def store(tmp_path: Path) -> SqliteDingtalkStore:
    return SqliteDingtalkStore(make_engine(f"sqlite:///{tmp_path}/d.db"))


def test_should_start_unbound(store: SqliteDingtalkStore) -> None:
    assert store.get() is None


def test_should_save_binding_open_to_everyone_by_default(store: SqliteDingtalkStore) -> None:
    b = store.save(client_id="dingabc", client_secret="s3cret", tenant_id=3, owner_user_id=9)
    assert (b.client_id, b.client_secret, b.tenant_id, b.owner_user_id) == (
        "dingabc",
        "s3cret",
        3,
        9,
    )
    assert b.group_scope is GroupScope.everyone and b.allowlist == ()
    assert store.get() == b


def test_should_hide_secret_in_repr(store: SqliteDingtalkStore) -> None:
    b = store.save(
        client_id="dingabc", client_secret="top-secret-value", tenant_id=None, owner_user_id=None
    )
    assert "top-secret-value" not in repr(b)


def test_should_replace_existing_binding(store: SqliteDingtalkStore) -> None:
    store.save(client_id="a", client_secret="1", tenant_id=None, owner_user_id=None)
    b = store.save(client_id="b", client_secret="2", tenant_id=None, owner_user_id=None)
    assert store.get() == b and b.client_id == "b"


def test_should_update_policy_and_dedupe_allowlist(store: SqliteDingtalkStore) -> None:
    store.save(client_id="a", client_secret="1", tenant_id=None, owner_user_id=None)
    b = store.update_policy(GroupScope.allowlist, ["s1", "s2", "s1", " ", ""])
    assert b is not None and (b.group_scope, b.allowlist) == (GroupScope.allowlist, ("s1", "s2"))
    assert store.get() == b


def test_should_return_none_when_updating_policy_without_binding(
    store: SqliteDingtalkStore,
) -> None:
    assert store.update_policy(GroupScope.everyone, []) is None


def test_should_delete_binding(store: SqliteDingtalkStore) -> None:
    store.save(client_id="a", client_secret="1", tenant_id=None, owner_user_id=None)
    assert store.delete() is True and store.get() is None and store.delete() is False
