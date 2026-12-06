"""plans API 用例:Web 版 /plan——创建出方案、按钮审批(approve/cancel)、轮询终态。

最小 app(不 import main):真 PlanService + FakeClaude + SqlitePlanStore;
链路对齐 chat(tags 解析 + 技能点名 + resolve_model + 锚点回填)。
"""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routes import router
from application.plan_service import PlanService
from application.ports import ClaudeResult
from config import Settings
from infrastructure.db import make_engine
from infrastructure.repositories import (
    SqliteMessageLedger,
    SqliteModelStore,
    SqlitePlanStore,
    SqliteProjectStore,
    SqliteSessionStore,
    SqliteSkillPackStore,
    SqliteTurnEventStore,
)


class FakeClaude:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    async def run(self, prompt, session_id=None, *, packs=(), cwd=None,
                  model=None, permission_mode=None,
                  recorder=None, approval=False,
                  new_session_id=None, msg_uuid=None, interrupt=False):
        self.calls.append({"prompt": prompt, "packs": tuple(packs), "cwd": cwd,
                           "mode": permission_mode, "model": model,
                           "recorder": recorder})
        n = len(self.calls)
        if permission_mode == "plan":
            return ClaudeResult(text=f"方案:{prompt}", session_id=f"cc-p{n}")
        return ClaudeResult(text=f"执行结果:{prompt[:12]}", session_id=session_id)


@pytest.fixture()
def env(tmp_path: Path):
    engine = make_engine(f"sqlite:///{tmp_path}/t.db")
    projects = SqliteProjectStore(engine, work_root=tmp_path / "work")
    project = projects.create("wxid_t", "demo")
    fake = FakeClaude()
    app = FastAPI()
    app.include_router(router)
    app.state.settings = Settings(_env_file=None, admin_key="k")
    app.state.projects = projects
    app.state.sessions = SqliteSessionStore(engine)
    app.state.models = SqliteModelStore(engine)
    app.state.skill_packs = SqliteSkillPackStore(engine)
    app.state.ledger = SqliteMessageLedger(engine)  # /turns 取回执要它
    app.state.claude = fake  # /turns 死轮甄别要问池忙闲
    app.state.turn_events = SqliteTurnEventStore(engine)
    app.state.plan_service = PlanService(claude=fake, plans=SqlitePlanStore(engine))
    client = TestClient(app, headers={"x-admin-key": "k"})
    return client, app.state, fake, project


def test_创建方案_plan模式_锚点回填(env):
    client, st, fake, project = env
    r = client.post("/api/plans", json={"project_id": project.id, "text": "重构登录"})
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "pending" and body["plan_text"] == "方案:重构登录"
    assert body["session_id"].startswith("cc-p")
    assert fake.calls[0]["mode"] == "plan" and fake.calls[0]["cwd"] == project.cwd
    # 无锚点会话首用即回填,后续对话可续
    cur = st.sessions.ensure_current(project.id)
    assert cur.cc_session_id == body["session_id"]


def test_建方案响应带回聊天线id_前端锚定轮询用(env):
    """未传 session_id 时后端 ensure_current 建新线——响应必须带 chat_session_id,
    前端锚定后 5s 事件轮询才会启动(热 plan 后台跑,轮询是事件流唯一上屏通道)。"""
    client, st, _fake, project = env
    r = client.post("/api/plans", json={"project_id": project.id, "text": "任务"})
    assert r.status_code == 200
    cur = st.sessions.ensure_current(project.id)
    assert r.json()["chat_session_id"] == cur.id


def test_建方案也落事件流_混合会话时间线不缺plan轮(env):
    client, st, fake, project = env
    r = client.post("/api/plans", json={"project_id": project.id, "text": "重构登录"})
    assert r.status_code == 200
    assert fake.calls[0]["recorder"] is not None  # 与 chat 同构:plan 轮落 turn_event
    cur = st.sessions.ensure_current(project.id)
    evs = st.turn_events.events_of(cur.id)
    # prompt 带 /plan 前缀:与前端乐观气泡同文本,接管无跳变
    assert any(e.kind == "prompt" and e.text == "/plan 重构登录" for e in evs)


def test_任务描述恰含plan字符集_不误422(env):
    """lstrip("/plan") 是字符集语义:"nap" 会被剥空;改 removeprefix 只剥前缀。"""
    client, _st, _fake, project = env
    r = client.post("/api/plans", json={"project_id": project.id, "text": "nap"})
    assert r.status_code == 200  # 不是 422("nap" 是合法任务描述)


def test_批准后可轮询至终态(env):
    client, _st, _fake, project = env
    pid = client.post("/api/plans",
                      json={"project_id": project.id, "text": "任务"}).json()["id"]
    r = client.post(f"/api/plans/{pid}/approve")
    assert r.status_code == 200 and r.json()["status"] == "running"
    final = client.get(f"/api/plans/{pid}")
    assert final.status_code == 200
    assert final.json()["status"] == "done"  # FakeClaude 秒完,同轮询即终态
    assert final.json()["result"].startswith("执行结果")


def test_重复批准与不存在(env):
    client, _st, _fake, project = env
    pid = client.post("/api/plans",
                      json={"project_id": project.id, "text": "任务"}).json()["id"]
    assert client.post(f"/api/plans/{pid}/approve").status_code == 200
    assert client.post(f"/api/plans/{pid}/approve").status_code == 409  # 已 running
    assert client.post("/api/plans/999/approve").status_code == 404
    assert client.get("/api/plans/999").status_code == 404


def test_取消语义(env):
    client, _st, _fake, project = env
    pid = client.post("/api/plans",
                      json={"project_id": project.id, "text": "任务"}).json()["id"]
    assert client.post(f"/api/plans/{pid}/cancel").json()["status"] == "cancelled"
    pid2 = client.post("/api/plans",
                       json={"project_id": project.id, "text": "再一个"}).json()["id"]
    client.post(f"/api/plans/{pid2}/approve")
    assert client.post(f"/api/plans/{pid2}/cancel").status_code == 409  # 开工了


def test_项目不存在422或404(env):
    client, _st, _fake, _project = env
    assert client.post("/api/plans", json={"project_id": 999, "text": "x"}).status_code == 404
    assert client.post("/api/plans", json={"project_id": 1, "text": "  "}).status_code == 422


def test_建方案半途被取消_落text与error终态(env):
    """与 chat 同款:发送方中断是这一轮的结局——只落 text 不算终态,
    界面要等 180 秒死轮甄别才停转圈;补一条同文本 error 立刻终态。"""
    import asyncio

    client, st, fake, project = env

    async def cancelled_run(*a, **kw):
        raise asyncio.CancelledError()

    fake.run = cancelled_run
    with pytest.raises(Exception):  # noqa: B017  # 取消链路的异常形态由 TestClient 包裹
        client.post("/api/plans", json={"project_id": project.id, "text": "重构登录"})
    cur = st.sessions.ensure_current(project.id)
    kinds = [(e.kind, e.text) for e in st.turn_events.events_of(cur.id)]
    assert ("text", "⏹ 发送方中断,本轮已取消") in kinds
    assert ("error", "⏹ 发送方中断,本轮已取消") in kinds, kinds
    b = client.get(f"/api/sessions/{cur.id}/turns").json()["blocks"][0]
    assert b["reply"] == "⏹ 发送方中断,本轮已取消" and b["state"] == "done"
