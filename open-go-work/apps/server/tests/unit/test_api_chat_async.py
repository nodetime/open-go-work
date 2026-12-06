"""P4+P5:Web 链异步发送(发送即返回)+ 提交落库(重启不丢消息)。

覆盖:/api/chat 受理即回(async 形态、不再阻塞整轮)、后台轮异常落账不
静默、message_submission 状态机(queued→running→settled;取消/重启 →
interrupted)、方案会话模式轮的 pending-plan 查询口、e016 迁移对称性。
"""
from __future__ import annotations

import asyncio
import time
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routes import router
from application.ports import ClaudeExecutionError, ClaudeResult
from config import Settings
from infrastructure.db import make_engine
from infrastructure.repositories import (
    SqliteMessageSubmissionStore,
    SqliteModelStore,
    SqlitePlanStore,
    SqliteProjectStore,
    SqliteSessionStore,
    SqliteSkillPackStore,
    SqliteTurnEventStore,
)


class FakeClaude:
    """ClaudeRunner fake:可挂起(gate)模拟长轮;error 注入失败/取消。"""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.error: Exception | None = None
        self.gate: asyncio.Event | None = None  # 非 None 时 run 挂在 gate 上
        self.loop: asyncio.AbstractEventLoop | None = None

    async def compact(self, session_id: str, *, cwd=None, model=None) -> ClaudeResult:
        return ClaudeResult(text="", session_id=session_id)

    async def run(self, prompt, session_id=None, *, packs=(), cwd=None, model=None,
                  permission_mode=None, new_session_id=None, recorder=None,
                  msg_uuid=None, approval=False, interrupt=False) -> ClaudeResult:
        self.loop = asyncio.get_running_loop()
        self.calls.append({"prompt": prompt, "session_id": session_id,
                           "msg_uuid": msg_uuid, "recorder": recorder,
                           "interrupt": interrupt})
        if self.gate is not None:
            await self.gate.wait()
        if self.error is not None:
            raise self.error
        return ClaudeResult(text=f"好的:{prompt}",
                            session_id=f"cc-new-{len(self.calls)}")


@pytest.fixture()
def env(tmp_path: Path):
    engine = make_engine(f"sqlite:///{tmp_path}/t.db")
    projects = SqliteProjectStore(engine, work_root=tmp_path / "work")
    project = projects.create("wxid_t", "demo")
    fake = FakeClaude()
    app = FastAPI()
    app.include_router(router)
    app.state.settings = Settings(_env_file=None, admin_key="k",
                                  claude_model="env-model")
    app.state.projects = projects
    app.state.sessions = SqliteSessionStore(engine)
    app.state.models = SqliteModelStore(engine)
    app.state.skill_packs = SqliteSkillPackStore(engine)
    app.state.turn_events = SqliteTurnEventStore(engine)
    app.state.plans = SqlitePlanStore(engine)
    app.state.message_submissions = SqliteMessageSubmissionStore(engine)
    app.state.claude = fake
    # 必须进上下文管理:TestClient 裸用时每个请求各起一个 event loop,
    # 请求返回即关 loop——chat 后台轮(P4)会被连带取消,误标 interrupted。
    # with 存续期间 portal(与 loop)跨请求常驻,与生产 uvicorn 同构
    client = TestClient(app, headers={"x-admin-key": "k"})
    client.__enter__()
    yield client, app.state, fake, project
    # 兜底:失败用例可能留下挂起的后台轮,先取消排干再关 portal
    # (不排干的话 portal 关闭要等它,teardown 卡分钟级)
    for t in list(getattr(app.state, "chat_turns", None) or []):
        if fake.loop is not None:
            fake.loop.call_soon_threadsafe(t.cancel)
    deadline = time.monotonic() + 5
    while getattr(app.state, "chat_turns", None) and time.monotonic() < deadline:
        time.sleep(0.02)
    client.__exit__(None, None, None)


def _drain(st, *, timeout: float = 5.0) -> None:
    """等 chat 后台轮收口(app.state.chat_turns 清空)。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not (getattr(st, "chat_turns", None) or []):
            return
        time.sleep(0.02)
    pytest.fail("chat 后台轮未在时限内收口")


def _wait_calls(fake, n: int, timeout: float = 5.0) -> None:
    """等后台轮起跑(fake.calls 到位):create_task 到实际执行有一拍调度差。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if len(fake.calls) >= n:
            return
        time.sleep(0.02)
    pytest.fail(f"后台轮 {timeout}s 内未起跑(期望 {n} 次调用)")


def _sub_rows(st, session_id: int) -> list:
    return [r for r in st.message_submissions.list_of(session_id)]


# --------------------------------------------------------------- S1 异步受理
def test_chat受理即回_不等整轮(env):
    """run 挂起时 POST 立即返回:async 形态(reply 空、带 turn_no/msg_uuid/state),
    轮在后台继续——这就是「发送即返回」。"""
    client, st, fake, project = env
    fake.gate = asyncio.Event()
    t0 = time.monotonic()
    r = client.post("/api/chat", json={"project_id": project.id, "text": "长活"})
    elapsed = time.monotonic() - t0
    assert r.status_code == 200
    body = r.json()
    assert body["async_"] is True
    assert body["reply"] == ""
    assert body["state"] == "queued"
    assert isinstance(body["turn_no"], int) and body["turn_no"] >= 1
    assert body["msg_uuid"]
    assert elapsed < 2.0  # 几百毫秒级受理,不是等整轮
    _wait_calls(fake, 1)  # 后台轮已起跑(挂起中;调度有一拍差,轮询等)
    # 提交行已落账且未终态:受理时 queued,起跑后 running(两者都算「活」)
    rows = _sub_rows(st, st.sessions.current_of(project.id).id)
    assert [x.state for x in rows] == ["queued"] or \
        [x.state for x in rows] == ["running"]

    fake.loop.call_soon_threadsafe(fake.gate.set)
    _drain(st)
    cur = st.sessions.current_of(project.id)
    # 后台轮收尾:锚点回写(fake 不落 result 事件——那是真 runner 的职责,
    # 此处以锚点回写证明成功路径跑完)+ 提交行终态 settled
    assert cur.cc_session_id == "cc-new-1"
    assert [x.state for x in _sub_rows(st, cur.id)] == ["settled"]


def test_chat后台Claude执行失败_受理仍200_失败落账不静默(env):
    """失败不再 502(HTTP 已返回):error 事件落账、提交行 settled(带原因)。"""
    client, st, fake, project = env
    fake.error = ClaudeExecutionError("claude 退出码 1: boom")
    r = client.post("/api/chat", json={"project_id": project.id, "text": "干活"})
    assert r.status_code == 200 and r.json()["async_"] is True
    _drain(st)
    cur = st.sessions.current_of(project.id)
    evs = st.turn_events.events_of(cur.id)
    assert any(e.kind == "error" and "退出码" in e.text for e in evs), \
        [(e.kind, e.text) for e in evs]
    rows = _sub_rows(st, cur.id)
    assert rows[0].state == "settled"
    assert "退出码" in rows[0].detail


def test_chat后台意外异常_也落账不静默(env):
    """run 抛非 Claude 系异常:同样落 error 事件 + 提交行终态化,不静默吞。"""
    client, st, fake, project = env
    fake.error = RuntimeError("edge!")
    r = client.post("/api/chat", json={"project_id": project.id, "text": "边界"})
    assert r.status_code == 200
    _drain(st)
    cur = st.sessions.current_of(project.id)
    evs = st.turn_events.events_of(cur.id)
    assert any(e.kind == "error" and "意外异常" in e.text for e in evs), \
        [(e.kind, e.text) for e in evs]
    assert _sub_rows(st, cur.id)[0].state == "settled"


def test_chat取消路径_半途轮留痕_提交行interrupted(env):
    """任务被取消(服务关停语义):中断标记照旧落账,提交行标 interrupted。"""
    client, st, fake, project = env
    fake.gate = asyncio.Event()
    r = client.post("/api/chat", json={"project_id": project.id, "text": "将被中断"})
    assert r.status_code == 200
    _wait_calls(fake, 1)  # 任务到 gate 上再取消:保证取消落在执行段
    tasks = list(st.chat_turns)
    assert len(tasks) == 1
    for t in tasks:
        fake.loop.call_soon_threadsafe(t.cancel)
    _drain(st)
    cur = st.sessions.current_of(project.id)
    kinds = [(e.kind, e.text) for e in st.turn_events.events_of(cur.id)]
    assert any(k == "error" and "发送方中断" in t for k, t in kinds), kinds
    assert _sub_rows(st, cur.id)[0].state == "interrupted"


def test_chat成功路径_锚点回写与uuid一致(env):
    """后台轮成功:cc 锚回写、msg_uuid 与 prompt 事件同值、响应 turn_no 即事件轮。"""
    client, st, fake, project = env
    s = st.sessions.ensure_current(project.id, "线")
    r = client.post("/api/chat",
                    json={"project_id": project.id, "session_id": s.id, "text": "对账"})
    body = r.json()
    _drain(st)
    s2 = st.sessions.get(s.id)
    assert s2.cc_session_id == "cc-new-1"
    prompts = [e for e in st.turn_events.events_of(s.id) if e.kind == "prompt"]
    assert prompts[-1].msg_uuid == body["msg_uuid"] == fake.calls[0]["msg_uuid"]
    assert prompts[-1].turn_no == body["turn_no"]


# --------------------------------------------------------------- S3 提交落库
def test_提交行状态机_受理queued_起跑running_终态settled(env):
    client, st, fake, project = env
    fake.gate = asyncio.Event()
    client.post("/api/chat", json={"project_id": project.id, "text": "状态机"})
    cur0 = st.sessions.current_of(project.id)
    # 受理段快照:queued 或已起跑的 running(受理即写、起跑即迁,都算活态)
    seen = {r.state for r in _sub_rows(st, cur0.id)}
    assert seen & {"queued", "running"}, seen
    _wait_calls(fake, 1)  # 等后台轮真正起跑(fake.loop 已设)再放闸,否则竞态 flaky(实测 5 跑 2 挂)
    fake.loop.call_soon_threadsafe(fake.gate.set)
    _drain(st)
    row = _sub_rows(st, cur0.id)[0]
    assert row.state == "settled" and row.settled_at is not None
    assert row.msg_uuid and row.text == "状态机" and row.turn_no >= 1


def test_重启恢复_遗留行标interrupted_不重投(env):
    """startup 清扫:queued/running 全部终态化 interrupted(detail 注明重启),
    settled 不动;不自动重投(没有新的 claude 调用)。"""
    _client, st, fake, project = env
    s = st.sessions.ensure_current(project.id, "线")
    sid = st.message_submissions.create(s.id, 1, "u-1", "排队中的")
    rid = st.message_submissions.create(s.id, 2, "u-2", "跑着的")
    st.message_submissions.mark(rid, "running")
    did = st.message_submissions.create(s.id, 3, "u-3", "已完的")
    st.message_submissions.mark(did, "settled")

    n = st.message_submissions.interrupt_stale(detail="服务重启 2026-12-03 12:00 +08:00")
    assert n == 2
    rows = {r.id: r for r in st.message_submissions.list_of(s.id)}
    assert rows[sid].state == "interrupted"
    assert rows[rid].state == "interrupted"
    assert "服务重启" in rows[sid].detail
    assert rows[did].state == "settled"  # 已结算的不动
    assert fake.calls == []  # 不重投


def test_提交落库缺装配时降级_不炸受理(env):
    """app 未挂 submissions(旧装配/裁剪环境):受理与后台轮照常,只是不记账。"""
    client, st, fake, project = env
    del st.message_submissions
    r = client.post("/api/chat", json={"project_id": project.id, "text": "裸装配"})
    assert r.status_code == 200 and r.json()["async_"] is True
    _drain(st)
    assert len(fake.calls) == 1


# --------------------------------------------------------------- 方案模式轮
def test_chat方案模式轮_异步落pending_查询口可挂卡(env):
    """plan 会话模式轮:响应无 plan_id(异步),待审方案经 /api/chat/pending-plan
    轮询取回——前端挂卡的替代通道。"""
    client, st, _fake, project = env
    s = st.sessions.create(project.id, "方案线")
    st.sessions.set_current(project.id, s.id)
    client.patch(f"/api/sessions/{s.id}", json={"permission_mode": "plan"})
    r = client.post("/api/chat", json={"project_id": project.id, "text": "建个文件"})
    body = r.json()
    assert body["async_"] is True and body["plan_id"] is None
    _drain(st)
    got = client.get("/api/chat/pending-plan").json()
    assert got is not None and got["status"] == "pending"
    assert got["plan_text"].startswith("好的:")
    assert st.plans.get(got["id"]).status == "pending"


def test_pending_plan查询口_无待审回null(env):
    client, _st, _fake, _project = env
    assert client.get("/api/chat/pending-plan").json() is None


# --------------------------------------------------------------- 兼容分支
def test_chat兼容分支仍是同步形态(env):
    """/compact 与微信指令引导:即时答复,async_ 为 False、reply 有值。"""
    client, st, fake, project = env
    r = client.post("/api/chat", json={"project_id": project.id, "text": "/模型 2"})
    assert r.json()["async_"] is False and "微信端指令" in r.json()["reply"]
    s = st.sessions.ensure_current(project.id, "长线")
    st.sessions.save_cc_session(s.id, "cc-long")
    r = client.post("/api/chat", json={"project_id": project.id, "text": "/compact"})
    assert "已压缩" in r.json()["reply"]
    assert fake.calls == []


def test_chat_interrupt透传_缺省False_显式True(env):
    """Interrupt & send(2026-12-06):/api/chat 的 interrupt 字段透传到
    runner——缺省 False(不打断),显式 True(打断转向)。"""
    client, st, fake, project = env
    r1 = client.post("/api/chat", json={"project_id": project.id, "text": "普通"})
    assert r1.status_code == 200
    _wait_calls(fake, 1)
    r2 = client.post("/api/chat", json={
        "project_id": project.id, "text": "停下,改做这个", "interrupt": True})
    assert r2.status_code == 200
    _wait_calls(fake, 2)
    _drain(st)
    assert fake.calls[0]["interrupt"] is False
    assert fake.calls[1]["interrupt"] is True
