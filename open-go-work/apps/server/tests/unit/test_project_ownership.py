"""新建/导入项目的归属解析:登录用户(退超管)的个人租户。"""
from types import SimpleNamespace
from typing import Any

from api.ownership import resolve_personal_ownership


class _Tenants:
    def first_superadmin_id(self) -> int:
        return 3

    def user_by_id(self, user_id: int) -> Any:
        return SimpleNamespace(id=user_id)

    def memberships_of_user(self, _user_id: int) -> list[Any]:
        return [
            SimpleNamespace(role="member", tenant_id=1),
            SimpleNamespace(role="owner", tenant_id=2),
        ]

    def tenant_by_id(self, tenant_id: int) -> Any:
        return SimpleNamespace(id=tenant_id, is_personal=tenant_id == 2)


def _request(tenants: Any) -> Any:
    state = SimpleNamespace(tenant_store=tenants)
    return SimpleNamespace(app=SimpleNamespace(state=state), cookies={})


def test_should_fall_back_to_superadmin_personal_tenant_when_no_session() -> None:
    assert resolve_personal_ownership(_request(_Tenants())) == (2, 3)


def test_should_return_none_pair_when_tenant_store_missing() -> None:
    assert resolve_personal_ownership(_request(None)) == (None, None)


def test_should_assign_owner_only_to_unowned_projects_of_sender(tmp_path) -> None:
    """飞书会话首次建出的「默认」项目补上绑定者归属;已有归属的不被覆盖。"""
    import sqlalchemy as sa

    from infrastructure.db import make_engine
    from infrastructure.repositories import SqliteProjectStore

    engine = make_engine(f"sqlite:///{tmp_path}/o.db")
    store = SqliteProjectStore(engine, work_root=tmp_path / "w")
    store.ensure_default("feishu:oc_1")
    store.create("feishu:oc_2", "已归属", slug="owned", tenant_id=7, owner_user_id=70)
    assert store.assign_unowned("feishu:oc_1", 3, 9) == 1
    assert store.assign_unowned("feishu:oc_1", 3, 9) == 0  # 幂等:已有归属不再改
    assert store.assign_unowned("feishu:oc_2", 3, 9) == 0  # 他人的归属不抢
    with engine.connect() as c:
        query = sa.text("SELECT name, tenant_id, owner_user_id FROM project")
        rows = {r[0]: (r[1], r[2]) for r in c.execute(query)}
    assert rows["默认"] == (3, 9)
    assert rows["已归属"] == (7, 70)
