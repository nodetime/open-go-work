"""ModelStore:CRUD + default/vision 唯一性。"""
import pytest
from sqlalchemy import create_engine

from domain.model_router import ModelEntry
from infrastructure.repositories import Base, SqliteModelStore


@pytest.fixture()
def store():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    return SqliteModelStore(engine)


def test_create与list(store):
    store.create(ModelEntry(alias="glm", litellm_model="openai/glm-4.7"))
    assert store.list_all()[0].alias == "glm"


def test_同名alias拒绝(store):
    store.create(ModelEntry(alias="glm", litellm_model="x"))
    with pytest.raises(ValueError, match="同名"):
        store.create(ModelEntry(alias="glm", litellm_model="y"))


def test_设默认清其他默认(store):
    a = store.create(ModelEntry(alias="a", litellm_model="x"))
    b = store.create(ModelEntry(alias="b", litellm_model="y"))
    store.update(a, is_default=True)
    store.update(b, is_default=True)
    defaults = [e for e in store.list_all() if e.is_default]
    assert [e.alias for e in defaults] == ["b"]


def test_视觉位同理唯一(store):
    a = store.create(ModelEntry(alias="a", litellm_model="x"))
    b = store.create(ModelEntry(alias="b", litellm_model="y"))
    store.update(a, is_vision=True)
    store.update(b, is_vision=True)
    assert [e.alias for e in store.list_all() if e.is_vision] == ["b"]


def test_update与delete(store):
    mid = store.create(ModelEntry(alias="a", litellm_model="x"))
    assert store.update(mid, remark="旗舰", enabled=False) is True
    e = store.list_all()[0]
    assert (e.remark, e.enabled) == ("旗舰", False)
    assert store.delete(mid) is True and store.list_all() == []
