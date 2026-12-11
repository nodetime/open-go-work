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
