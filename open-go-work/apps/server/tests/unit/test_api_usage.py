"""usage API 用例:全局各项目聚合(pN 映射项目名)+ 会话上下文占用。

scan 挂 app.state(组装根注入),路由只见可调用 + domain 聚合。
"""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routes import router
from config import Settings
from domain.usage import UsageRecord
from infrastructure.repositories import SqliteProjectStore


def rec(sid: str, pkey: str, model: str, ts: str, inp: int, out: int,
        cr: int = 0, cc: int = 0) -> UsageRecord:
    return UsageRecord(session_id=sid, project_key=pkey, model=model, ts=ts,
                       req_id=f"{sid}-{ts}", input_tokens=inp, output_tokens=out,
                       cache_read=cr, cache_creation=cc)


@pytest.fixture()
def env(tmp_path: Path):
    from infrastructure.db import make_engine

    store = SqliteProjectStore(
        make_engine(f"sqlite:///{tmp_path}/t.db"), work_root=tmp_path / "work"
    )
    project = store.create("wxid_t", "demo")  # cwd = work/p1
    records = [
        rec("s1", "p1", "glm-5.3", "2026-09-24T01:00:00Z", 100, 10, cr=1000),
        rec("s1", "p1", "glm-5.3", "2026-09-24T09:00:00Z", 300, 20, cr=700, cc=100),
        rec("s2", "p1", "glm-5.3-flash", "2026-09-24T03:00:00Z", 50, 5),
        rec("s9", "p7", "glm-5.3", "2026-09-24T04:00:00Z", 7, 1),  # 已删项目
    ]
    app = FastAPI()
    app.include_router(router)
    app.state.settings = Settings(_env_file=None, admin_key="k")
    from infrastructure.repositories import SqliteModelStore

    app.state.models = SqliteModelStore(
        make_engine(f"sqlite:///{tmp_path}/models.db"))  # usage_context 反查登记窗口
    from infrastructure.repositories import SqliteSessionStore

    app.state.projects = store
    app.state.sessions = SqliteSessionStore(make_engine(f"sqlite:///{tmp_path}/t.db"))
    app.state.scan_usage = lambda: records
    client = TestClient(app, headers={"x-admin-key": "k"})
    return client, project


def test_全局聚合_映射项目名(env):
    client, project = env
    body = client.get("/api/usage").json()
    rows = {r["project_key"]: r for r in body["projects"]}
    p1 = rows["p1"]
    assert p1["project_id"] == project.id and p1["name"] == "demo"
    assert p1["requests"] == 3 and p1["input_tokens"] == 450
    assert p1["cache_read"] == 1700 and p1["total"] == 450 + 35 + 1700 + 100
    assert p1["models"] == {"glm-5.3": 2, "glm-5.3-flash": 1}
    assert rows["p7"]["project_id"] is None  # 工作区还在但项目已删
    assert body["total"]["requests"] == 4


def test_会话上下文占用(env):
    client, _project = env
    body = client.get("/api/usage/context",
                      params={"cc": "s1"}).json()
    assert body["context_tokens"] == 300 + 700 + 100  # 最末请求 in+cr+cc
    assert body["requests"] == 2 and body["input_tokens"] == 400
    assert body["model"] == "glm-5.3"  # 最末请求所用模型
    assert body["context_limit"] == 1_000_000  # glm-5 命中百万(用户实情:全系 glm-5.3+)
    # 登记窗口优先:给 glm-5.3 登记自定义窗口,分母即改(设置页可编辑的底层)
    st = client.app.state
    from domain.model_router import ModelEntry

    mid = st.models.create(ModelEntry(
        alias="glm-5.3", litellm_model="glm-5.3", context_window=128_000))
    body2 = client.get("/api/usage/context", params={"cc": "s1"}).json()
    assert body2["context_limit"] == 128_000
    st.models.update(mid, context_window=0)  # 清回自动
    back = client.get("/api/usage/context", params={"cc": "s1"}).json()
    assert back["context_limit"] == 1_000_000
    empty = client.get("/api/usage/context", params={"cc": "nope"}).json()
    assert empty["context_tokens"] == 0 and empty["requests"] == 0
    assert empty["context_limit"] == 1_000_000  # 无记录也有分母(默认档)


def test_全局含daily热力与会话明细(env):
    from infrastructure.db import make_engine
    from infrastructure.repositories import SqliteSessionStore

    # 固定路径残留库清一次(schema 随 ORM 演进)
    __import__("pathlib").Path("/tmp/t-usage-s.db").unlink(missing_ok=True)
    client, project = env
    # 给 s1 一个可映射的会话标题(经 chat_session 锚点)
    st = client.app.state
    st.sessions = SqliteSessionStore(make_engine(f"sqlite:///{__import__('pathlib').Path('/tmp/t-usage-s.db')}"))
    s = st.sessions.create(project.id, "主线")
    st.sessions.save_cc_session(s.id, "s1")
    body = client.get("/api/usage").json()
    p1 = next(r for r in body["projects"] if r["project_key"] == "p1")
    assert p1["daily"][-1]["date"]  # 序列在
    assert any(x["cc_session_id"] == "s1" and x["title"] == "主线" for x in p1["sessions"])
    assert any(c["hour"] == 9 for c in body["heatmap"])  # tz+8:01Z → 9 点段


def test_context带构成明细_历史估算与系统工具推算(env, tmp_path):
    """弹卡数据口:history(转录估算)+ fixed(总量-历史)+ top5 轮次。"""

    client, _project = env
    app_state = client.app.state
    sessions = app_state.sessions
    s = sessions.ensure_current(app_state.projects.list_all()[0].id, "线")
    sessions.save_cc_session(s.id, "cc-ctx", "t")
    # 转录:两轮消息(中文为主,估算按字计)
    def fake_read(cc, limit=60):
        assert cc == "cc-ctx"
        return [
            {"role": "user", "text": "第一句话十个字啊", "ts": None},
            {"role": "assistant", "text": "收到第一轮", "ts": None},
            {"role": "user", "text": "第二句话也是十个字", "ts": None},
        ]

    app_state.read_history = fake_read
    r = client.get("/api/usage/context", params={"cc": "cc-ctx"}).json()
    assert r["history_tokens"] > 0
    assert r["breakdown"] and r["breakdown"][0]["tokens"] >= r["breakdown"][-1]["tokens"]
    assert r["fixed_tokens"] >= 0
