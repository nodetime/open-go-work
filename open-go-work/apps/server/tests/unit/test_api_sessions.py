"""会话 API 用例:最小 FastAPI app(不 import main,避免拉起 ilink bridge)+ 文件内存库。

覆盖:会话 CRUD 与当前指针、chat 显式携带或走当前指针(链路对齐微信:
always_on 包 + resolve_model)、messages 按 session 过滤、失效指针回退。
"""
from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from api.routes import router
from application.ports import ClaudeExecutionError, ClaudeResult
from config import Settings
from domain.model_router import ModelEntry
from domain.timeutil import to_display
from infrastructure.db import make_engine
from infrastructure.repositories import (
    MessageRecordRow,
    ProjectRow,
    SqliteMessageLedger,
    SqliteMessageSubmissionStore,
    SqliteModelStore,
    SqlitePlanStore,
    SqliteProjectStore,
    SqliteSessionStore,
    SqliteSkillPackStore,
    SqliteTurnEventStore,
)


class FakeClaude:
    """ClaudeRunner fake:记录调用参数,回固定文案 + 新 cc 锚点;error 注入失败。"""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.error: Exception | None = None
        self.busy_sids: set[str] = set()  # is_busy 命中集(删除防忙线)
        self.closed_sids: list[str] = []  # close_session 收口记录
        self.compacts: list[tuple[str, str | None, str | None]] = []  # compact 调用记录
        self.loop: asyncio.AbstractEventLoop | None = None  # P4:后台轮的宿主 loop

    def is_busy(self, cc_session_id: str) -> bool:
        return cc_session_id in self.busy_sids

    async def close_session(self, cc_session_id: str) -> None:
        self.closed_sids.append(cc_session_id)

    async def compact(
        self, session_id: str, *, cwd: str | None = None, model: str | None = None
    ) -> ClaudeResult:
        self.compacts.append((session_id, cwd, model))
        return ClaudeResult(text="", session_id=session_id)

    async def run(
        self,
        prompt: str,
        session_id: str | None = None,
        *,
        packs: tuple[str, ...] = (),
        cwd: str | None = None,
        model: str | None = None,
        permission_mode: str | None = None,
        new_session_id: str | None = None,
        recorder=None,
        msg_uuid: str | None = None,
        approval: bool = False,
        interrupt: bool = False,
    ) -> ClaudeResult:
        self.loop = asyncio.get_running_loop()  # P4:teardown 兜底取消后台轮用
        self.calls.append(
            {
                "prompt": prompt,
                "session_id": session_id,
                "packs": tuple(packs),
                "cwd": cwd,
                "model": model,
                "permission_mode": permission_mode,
                "recorder": recorder,
                "msg_uuid": msg_uuid,
            }
        )
        if self.error is not None:
            raise self.error
        return ClaudeResult(text=f"好的:{prompt}", session_id=f"cc-new-{len(self.calls)}")


def _make_read_history(seen: list[str]):
    """read_history 替身:记录被读的 cc 锚点;仅 cc-1 有转录内容。"""

    def read(session_id: str, limit: int = 60) -> list[dict[str, str]]:
        seen.append(session_id)
        if session_id == "cc-1":
            return [{"role": "user", "text": "早", "ts": ""}]
        return []

    return read


def _seed_turns(rec, *turns: list[tuple[str, str]]) -> None:
    """按轮落账:每个参数是一轮的 (kind, text) 序列;逐轮 begin/append/flush。

    工具事件走批量缓冲(P1-7),视图断言前必须清盘,否则账本里根本没有它。
    """
    for events in turns:
        rec.begin()
        for kind, text in events:
            rec.append(kind=kind, text=text, payload="{}")
        rec.flush()


@pytest.fixture()
def env(tmp_path: Path):
    """app + 全套 store(文件 SQLite,跨线程可见)+ FakeClaude 注入 app.state。

    P4 起 /api/chat 后台跑整轮:TestClient 必须进上下文(裸用时每请求各起
    一个 event loop,请求返回即关 loop,后台轮会被连带取消),teardown 先
    取消排干残余后台轮再关 portal。
    """
    engine = make_engine(f"sqlite:///{tmp_path}/t.db")
    projects = SqliteProjectStore(engine, work_root=tmp_path / "work")
    project = projects.create("wxid_t", "demo")
    seen: list[str] = []
    fake = FakeClaude()
    app = FastAPI()
    app.include_router(router)
    app.state.settings = Settings(
        _env_file=None, admin_key="k", claude_model="env-model", vision_model="env-vision"
    )
    app.state.projects = projects
    app.state.sessions = SqliteSessionStore(engine)
    app.state.models = SqliteModelStore(engine)
    app.state.skill_packs = SqliteSkillPackStore(engine)
    app.state.ledger = SqliteMessageLedger(engine)
    app.state.turn_events = SqliteTurnEventStore(engine)
    app.state.plans = SqlitePlanStore(engine)
    app.state.message_submissions = SqliteMessageSubmissionStore(engine)
    app.state.claude = fake
    from infrastructure import transcript
    app.state.rewind_transcript = transcript  # rewind 端点:组装根同款代持
    app.state.read_history = _make_read_history(seen)
    app.state.history_reads = seen  # 测试断言用:history 端点读过哪些 cc 锚点
    client = TestClient(app, headers={"x-admin-key": "k"})
    client.__enter__()
    yield client, app.state, fake, project, engine
    import time as _time
    for t in list(getattr(app.state, "chat_turns", None) or []):
        if fake.loop is not None:
            fake.loop.call_soon_threadsafe(t.cancel)
    deadline = _time.monotonic() + 5
    while getattr(app.state, "chat_turns", None) and _time.monotonic() < deadline:
        _time.sleep(0.02)
    client.__exit__(None, None, None)


def _drain(st, timeout: float = 5.0) -> None:
    """等 /api/chat 的后台轮收口(P4:受理即回,断言副作用前先等整轮跑完)。"""
    import time as _time
    deadline = _time.monotonic() + timeout
    while _time.monotonic() < deadline:
        if not (getattr(st, "chat_turns", None) or []):
            return
        _time.sleep(0.02)
    pytest.fail("chat 后台轮未在时限内收口")


def test_会话CRUD与指针(env):
    client, st, _fake, project, _engine = env
    cur = st.sessions.ensure_current(project.id, "首线")
    st.sessions.save_cc_session(cur.id, "cc-1", title_hint="首线")

    # POST 建线不移动指针
    r = client.post(f"/api/projects/{project.id}/sessions", params={"title": "调研线"})
    assert r.status_code == 200
    new = r.json()
    assert new["title"] == "调研线"
    assert new["project_id"] == project.id
    assert new["is_current"] is False and new["has_history"] is False
    assert st.sessions.current_of(project.id).id == cur.id

    # 列表:is_current 按指针,updated_at 有真实值
    rows = client.get(f"/api/projects/{project.id}/sessions").json()
    by_id = {s["id"]: s for s in rows}
    assert set(by_id) == {cur.id, new["id"]}
    assert by_id[cur.id]["is_current"] is True and by_id[new["id"]]["is_current"] is False
    assert by_id[cur.id]["has_history"] is True
    assert all(s["updated_at"] for s in rows)
    # 时区纪律:updated_at 出 ISO 带偏移(曾为 str(naive UTC) 脏值)
    assert all(s["updated_at"].endswith("+08:00") for s in rows)

    # select 移动指针;越界/跨项目 404
    assert (
        client.post(f"/api/projects/{project.id}/sessions/{new['id']}/select").status_code
        == 200
    )
    assert st.sessions.current_of(project.id).id == new["id"]
    assert client.post(f"/api/projects/{project.id}/sessions/9999/select").status_code == 404

    # PATCH:改名、改模型、传 null 清除模型(未传字段不动)
    r = client.patch(f"/api/sessions/{new['id']}", json={"title": "新名字"})
    assert r.status_code == 200 and r.json()["title"] == "新名字"
    assert r.json()["model_alias"] is None  # 上一步只传了 title
    r = client.patch(f"/api/sessions/{new['id']}", json={"model_alias": "glm"})
    assert r.json()["model_alias"] == "glm"
    r = client.patch(f"/api/sessions/{new['id']}", json={"model_alias": None})
    assert r.json()["model_alias"] is None  # null = 清除,跟随默认
    assert client.patch("/api/sessions/9999", json={"title": "x"}).status_code == 404

    # history:无 cc 锚点返回 [];有锚点读该线转录
    assert client.get(f"/api/sessions/{new['id']}/history").json() == []
    body = client.get(f"/api/sessions/{cur.id}/history").json()
    assert body == [{"role": "user", "text": "早", "ts": ""}]
    assert st.history_reads == ["cc-1"]  # 读的是该会话自己的 cc_session_id


def test_chat带session_id走指定线(env):
    client, st, fake, project, _engine = env
    s2 = st.sessions.create(project.id, "乙线")
    st.sessions.save_cc_session(s2.id, "cc-2")
    st.skill_packs.upsert_pack("deep-research", "深度调研")
    assert st.skill_packs.grant(project.id, "deep-research", always_on=True)
    st.models.create(ModelEntry(alias="glm", litellm_model="zhipu/glm-4.7", is_default=True))
    st.models.create(ModelEntry(alias="kimi", litellm_model="moonshot/kimi-k2"))

    r = client.post(
        "/api/chat",
        json={"project_id": project.id, "text": " 调研下竞品 ", "session_id": s2.id},
    )
    assert r.status_code == 200
    assert r.json()["async_"] is True  # P4:受理即回,回复不再走 HTTP
    _drain(st)
    call = fake.calls[0]
    assert call["session_id"] == "cc-2"  # resume 锚点 = 指定线的 cc_session_id
    assert call["packs"] == ("deep-research",)  # always_on 包随行(对齐微信)
    assert call["model"] == "glm"  # 会话无覆盖 → 目录默认条目
    assert call["cwd"] == project.cwd
    assert st.sessions.get(s2.id).cc_session_id == "cc-new-1"  # 后台轮回写锚点

    # 会话级模型覆盖生效
    st.sessions.set_model(s2.id, "kimi")
    client.post("/api/chat", json={"project_id": project.id, "text": "继续", "session_id": s2.id})
    _drain(st)
    assert fake.calls[1]["model"] == "kimi"

    # 404:会话不存在 / 会话不属于该项目 / 项目不存在
    assert client.post(
        "/api/chat", json={"project_id": project.id, "text": "x", "session_id": 9999}
    ).status_code == 404
    other = st.projects.create("wxid_t", "other")
    s3 = st.sessions.create(other.id, "别家线")
    assert (
        client.post(
            "/api/chat",
            json={"project_id": project.id, "text": "x", "session_id": s3.id},
        ).status_code
        == 404
    )
    assert client.post("/api/chat", json={"project_id": 424242, "text": "x"}).status_code == 404


def test_chat不带session_id走当前指针(env):
    client, st, fake, project, _engine = env
    cur = st.sessions.ensure_current(project.id, "主线")
    st.sessions.save_cc_session(cur.id, "cc-cur")

    # 模型目录为空 → env 值回退(ADR-014:同按网关别名传 model 槽);无包 → packs 空
    r = client.post("/api/chat", json={"project_id": project.id, "text": "接着说"})
    assert r.status_code == 200
    _drain(st)
    call = fake.calls[0]
    assert call["session_id"] == "cc-cur"
    assert call["model"] == "env-model"  # env 来源走 model 槽(单通道)
    assert call["packs"] == ()


def test_messages按session过滤(env):
    client, st, _fake, project, _engine = env
    s1 = st.sessions.create(project.id)
    s2 = st.sessions.create(project.id)
    st.ledger.record_outbound(
        in_reply_to=1, sender="wxid_t", text="甲线回复", status="replied",
        project_id=project.id, session_id=s1.id,
    )
    st.ledger.record_outbound(
        in_reply_to=2, sender="wxid_t", text="乙线回复", status="replied",
        project_id=project.id, session_id=s2.id,
    )
    rows = client.get("/api/messages", params={"session_id": s1.id}).json()
    assert [m["text"] for m in rows] == ["甲线回复"]
    assert len(client.get("/api/messages").json()) == 2  # 不带参数不过滤
    # 时区纪律:出界面 ISO 带偏移,前端 new Date 可靠(iOS 不误解析)
    assert rows[0]["created_at"].endswith("+08:00")
    # limit 上下界:负数不再直透 SQL LIMIT 等于无限制
    assert client.get("/api/messages", params={"limit": -1}).status_code == 422
    assert client.get("/api/messages", params={"limit": 99999}).status_code == 422


def test_失效指针回退(env):
    client, st, fake, project, engine = env
    s = st.sessions.create(project.id, "将失效的线")
    st.sessions.set_current(project.id, s.id)
    with Session(engine) as db:  # 模拟指针指向已删行
        db.get(ProjectRow, project.id).current_session_id = 424242
        db.commit()

    # GET sessions 正常:无当前线,全部 is_current=False
    rows = client.get(f"/api/projects/{project.id}/sessions").json()
    assert [x["is_current"] for x in rows] == [False]

    # chat 走 ensure_current 自动建新线(锚点空),执行后成为当前线
    r = client.post("/api/chat", json={"project_id": project.id, "text": "重新开始"})
    assert r.status_code == 200
    _drain(st)
    assert fake.calls[0]["session_id"] is None
    new_cur = st.sessions.current_of(project.id)
    assert new_cur.cc_session_id == "cc-new-1" and new_cur.title == "重新开始"


def test_会话项露出原生cc会话锚点(env):
    client, st, _fake, project, _engine = env
    cur = st.sessions.ensure_current(project.id, "锚点线")
    st.sessions.save_cc_session(cur.id, "cc-anchor-9", title_hint="锚点线")
    rows = client.get(f"/api/projects/{project.id}/sessions").json()
    by_title = {r["title"]: r for r in rows}
    assert by_title["锚点线"]["cc_session_id"] == "cc-anchor-9"  # 原生 id 露出
    assert by_title["锚点线"]["has_history"] is True


def test_chat井号技能点名_对齐微信链路(env):
    """#技能名 任务:tags 解析消费(不透传 CC),点名包挂载;#项目名剔除。"""
    client, st, _fake, project, _engine = env
    st.skill_packs.upsert_pack("pack-crawl", "爬虫引擎", alias="爬虫")
    st.skill_packs.grant(project.id, "pack-crawl")
    st.skill_packs.upsert_pack("pack-always", "常驻包")
    st.skill_packs.grant(project.id, "pack-always", always_on=True)

    r = client.post("/api/chat", json={"project_id": project.id,
                                       "text": "#爬虫 抓价格走势"})
    assert r.status_code == 200
    _drain(st)
    calls = _fake.calls
    assert calls[-1]["prompt"] == "抓价格走势"  # 井号被解析消费
    assert "pack-crawl" in calls[-1]["packs"]  # 点名包挂载(优先于常驻)
    assert "pack-always" in calls[-1]["packs"]  # 常驻照挂

    client.post("/api/chat", json={"project_id": project.id, "text": "#demo 你好"})
    _drain(st)
    assert calls[-1]["prompt"] == "你好"  # #项目名剔除(项目由左侧树选)


def test_chat斜杠指令前缀自动挂包(env):
    """/包名:指令 = 指令全名点名(CC headless 只认全名),非 always_on 包也随行。"""
    client, st, fake, project, _engine = env
    st.skill_packs.upsert_pack("copywriting", "文案包")
    st.skill_packs.grant(project.id, "copywriting", always_on=False)

    r = client.post(
        "/api/chat", json={"project_id": project.id, "text": "/copywriting:xhs 保温杯"}
    )
    assert r.status_code == 200
    _drain(st)
    call = fake.calls[-1]
    assert call["packs"] == ("copywriting",)  # 指令点名,包自动随行
    assert call["prompt"] == "/copywriting:xhs 保温杯"  # 原文透传


def test_chat斜杠指令白名单外包不挂(env):
    """未 grant 给项目的包名不自动挂(与 #点名同一白名单语义,防任意注入)。"""
    client, st, fake, project, _engine = env
    st.skill_packs.upsert_pack("other", "别的包")  # 目录有但未给项目开通
    r = client.post("/api/chat", json={"project_id": project.id, "text": "/other:cmd 干活"})
    assert r.status_code == 200
    _drain(st)
    assert fake.calls[-1]["packs"] == ()


def test_历史条目带deliveries列表_响应不因窄化类型炸(env):
    """回归(10-05 对话页历史消失事故):session_history 返回模型曾窄化为
    dict[str, str],注入 deliveries(list)后 ResponseValidationError 500,
    前端静默吞错显示空历史。条目含混合类型必须 200 且字段完整。"""
    client, st, _fake, project, _engine = env
    cur = st.sessions.ensure_current(project.id, "验证线")
    st.sessions.save_cc_session(cur.id, "cc-verify", title_hint="验证线")
    # 产出会被注入 deliveries 的 assistant 条目(含混合类型字段)
    st.read_history = lambda cc, limit=60: [
        {"role": "user", "text": "查时间", "ts": "2026-10-05T08:00:00Z"},
        {"role": "assistant", "text": "16:00", "ts": "2026-10-05T08:00:05Z"},
    ]
    r = client.get(f"/api/sessions/{cur.id}/history")
    assert r.status_code == 200
    body = r.json()
    assert body[0]["role"] == "user"
    # assistant 条目即使无对齐流水也有 deliveries 键(空列表),前端统一消费
    assert isinstance(body[1].get("deliveries", []), list)


def test_轮次视图_组装气泡步骤回复与回执(env):
    """ADR-001 刀二:events 服务端组装——prompt 气泡/折叠步骤/最终回复
    (带外键回执);无事件的会话返回 [](前端回退转录路径)。"""
    client, st, _fake, project, engine = env
    cur = st.sessions.ensure_current(project.id, "事件线")
    st.sessions.save_cc_session(cur.id, "cc-turns", title_hint="事件线")
    te = SqliteTurnEventStore(engine)
    led = st.ledger

    rec = te.recorder_for(cur.id)
    rec.begin()
    rec.append(kind="prompt", text="查个东西")
    rec.append(kind="thinking", text="先看文件")
    rec.append(kind="tool_use", tool="Read", text="a.py")
    rec.append(kind="tool_result", text="40 lines")
    out_id = led.record_outbound(in_reply_to=1, sender="s", text="结论:ok",
                                 status="sending")
    rec.append(kind="text", text="结论:ok")
    rec.append(kind="text", text="补充一句")  # 轮内多条 text:共用同一 outbound
    rec.bind_outbound(out_id)
    led.add_delivery(out_id, channel="ilink", status="sent")

    r = client.get(f"/api/sessions/{cur.id}/turns")
    assert r.status_code == 200
    data = r.json()
    assert data["fingerprint"] > 0
    blocks = data["blocks"]
    assert len(blocks) == 1
    b = blocks[0]
    assert b["prompt"] == "查个东西"
    # 中途的话也进步骤(过程叙事用);回复位规则不变
    assert [(s["kind"], s["tool"]) for s in b["steps"]] == [
        ("thinking", ""), ("tool_use", "Read"), ("tool_result", ""), ("text", ""), ("text", "")]
    assert b["reply"] == "补充一句"  # 轮内最后一个 text 胜出
    # H8:多条 text 事件同一 outbound,回执只展示一份(不重复累加)
    assert len(b["deliveries"]) == 1
    assert b["deliveries"][0]["channel"] == "ilink" and b["deliveries"][0]["status"] == "sent"

    # 无事件会话 → [](legacy 回退信号);ensure_current 返回指针线,故另起项目
    p2 = st.projects.create("wxid_t", "空项目")
    empty = st.sessions.ensure_current(p2.id, "空线")
    assert client.get(f"/api/sessions/{empty.id}/turns").json()["blocks"] == []


def test_web建项目即播种三流(env):
    """G2:播种只在 IM 链,Web-only 项目 AGENTS.md/三流目录永不建。"""
    client, st, _fake, _project, _engine = env
    r = client.post("/api/projects", params={
        "sender": "wxid_t", "name": "新项目", "slug": "new-proj"})
    assert r.status_code == 200
    pid = r.json()["project"]["id"]
    proj = next(p for p in st.projects.list_all() if p.id == pid)
    for d in ("uploads", "deliver", "tmp", "repos"):
        assert (Path(proj.cwd) / d).is_dir()
    assert "三流约定" in (Path(proj.cwd) / "AGENTS.md").read_text(encoding="utf-8")


def test_admin空key仅回环放行(env):
    """公网管理台裸奔的最后防线:未设 admin_key 时只认本机回环。"""
    client, st, _fake, _project, _engine = env
    st.settings.admin_key = ""
    # TestClient 的 client.host 是 "testclient"(非回环)→ 拒绝
    assert client.get("/api/messages").status_code == 401


def test_QR端点要鉴权(env):
    """登录二维码无凭据可拉=微信登录链路裸露。"""
    from types import SimpleNamespace

    from fastapi.testclient import TestClient as _TC

    client, _st, _fake, _project, _engine = env
    anon = _TC(client.app)  # 不带默认 key 头
    assert anon.get("/api/login/qrcode.svg").status_code == 401  # 无 key
    client.app.state.bridge = SimpleNamespace(
        status=lambda: {"qrcode_url": "https://login.example.com/x"})
    r = client.get("/api/login/qrcode.svg")  # 带 fixture 默认 key 头
    assert r.status_code == 200 and b"<svg" in r.content


def test_turns分页_before_seq取更早轮(env):
    """D7:超 200 事件的长会话,旧轮要有翻页入口。"""
    client, st, _fake, project, _engine = env
    s = st.sessions.ensure_current(project.id, "长线")
    rec = st.turn_events.recorder_for(s.id)
    for i in range(5):
        rec.begin()
        rec.append(kind="prompt", text=f"问{i}")
        rec.append(kind="text", text=f"答{i}")

    r1 = client.get(f"/api/sessions/{s.id}/turns", params={"limit": 4}).json()
    assert r1["has_more"] is True and len(r1["blocks"]) == 2
    assert r1["blocks"][0]["prompt"] == "问3"  # 最新窗口
    assert r1["oldest_seq"] == 7

    r2 = client.get(f"/api/sessions/{s.id}/turns",
                    params={"limit": 4, "before_seq": r1["oldest_seq"]}).json()
    assert r2["blocks"][0]["prompt"] == "问1"  # 更早一页
    assert r2["has_more"] is True

    r3 = client.get(f"/api/sessions/{s.id}/turns",
                    params={"limit": 4, "before_seq": r2["oldest_seq"]}).json()
    assert r3["blocks"][0]["prompt"] == "问0"
    assert r3["has_more"] is False  # 到底了


def test_grant语义拆分_包不存在404_已开通409(env):
    """已开通是状态冲突不是找不到,两种语义拆开,前端才好提示。"""
    client, st, _fake, project, _engine = env
    st.skill_packs.upsert_pack("deep-research", "深度调研")
    base = f"/api/projects/{project.id}/packs"
    assert client.post(base, params={"pack": "nope"}).status_code == 404
    assert client.post(base, params={"pack": "deep-research"}).status_code == 200
    assert client.post(base, params={"pack": "deep-research"}).status_code == 409


def test_chat带附件_切视觉模型(env):
    """附件安全网对 Web 生效:有附件时不再落非视觉模型(图片读不到)。"""
    client, st, fake, project, _engine = env
    st.models.create(ModelEntry(alias="glm", litellm_model="zhipu/glm-4.7",
                                is_default=True))
    st.models.create(ModelEntry(alias="vlm", litellm_model="zhipu/vlm",
                                is_vision=True))
    r = client.post(
        "/api/chat",
        json={"project_id": project.id, "text": "看图",
              "attachments": ["uploads/ghost.png"]},
    )
    assert r.status_code == 200
    _drain(st)
    assert fake.calls[0]["model"] == "vlm"  # 有附件 → 视觉模型,与微信链同语义


def test_chat每消息幂等播种_web链补齐存量项目(env):
    """ADR-002 D4 消息路径触发:web 链此前漏 seed(存量项目补不上 hooks)。"""
    client, _st, _fake, project, _engine = env
    seeded: list[str] = []
    client.app.state.seed_layout = lambda cwd, name: seeded.append(cwd)
    client.post("/api/chat", json={"project_id": project.id, "text": "在吗"})
    assert seeded == [project.cwd]  # web 消息触发了幂等播种


def test_chat的workflow前缀_注入编排提示(env):
    """/workflow 前缀(ADR-003 D7):提示增强,任务文本剥前缀。"""
    client, st, fake, project, _engine = env
    r = client.post(
        "/api/chat",
        json={"project_id": project.id, "text": "/workflow 并行审查登录与支付"},
    )
    assert r.status_code == 200
    _drain(st)
    p = fake.calls[0]["prompt"]
    assert "编排提示" in p and "Workflow 工具" in p
    assert p.rstrip().endswith("并行审查登录与支付")  # 前缀已剥,任务保留


def test_chat执行失败_受理200_失败落账可追因(env):
    """P4 行为变化:失败不再 HTTP 502(请求早已受理返回)——error 事件落账
    上屏、提交行 settled 带原因,断头轮同样可追因。"""
    client, st, fake, project, _engine = env
    fake.error = ClaudeExecutionError("claude 退出码 1: boom")
    r = client.post("/api/chat", json={"project_id": project.id, "text": "干活"})
    assert r.status_code == 200 and r.json()["async_"] is True
    _drain(st)
    cur = st.sessions.current_of(project.id)
    evs = st.turn_events.events_of(cur.id)
    assert any(e.kind == "error" and "退出码" in e.text for e in evs)
    row = st.message_submissions.list_of(cur.id)[-1]
    assert row.state == "settled" and "退出码" in row.detail


def test_turns视图_result终态取全文_超4000不截尾(env):
    client, st, _fake, project, _engine = env
    long_reply = "答" * 5000
    s = st.sessions.ensure_current(project.id, "长文线")
    rec = st.turn_events.recorder_for(s.id)
    rec.begin()
    rec.append(kind="prompt", text="长问题", payload="长问题")
    rec.append(kind="text", text=long_reply[:4000], payload="{}")
    rec.append(kind="result", text=long_reply[:4000],
               payload=json.dumps({"type": "result", "result": long_reply},
                                  ensure_ascii=False))
    blocks = client.get(f"/api/sessions/{s.id}/turns").json()["blocks"]
    assert len(blocks) == 1
    assert blocks[0]["reply"] == long_reply  # 全文,不吃 4000 截断
    assert blocks[0]["prompt"] == "长问题"


def test_turns窗口切半轮_残块不出_翻页游标在真实起点(env):
    """事件窗口按 seq 硬切:起点落在轮中间时,该轮不出空 prompt 残块。"""
    client, st, _fake, project, _engine = env
    s = st.sessions.ensure_current(project.id, "切半线")
    rec = st.turn_events.recorder_for(s.id)
    for i in range(3):
        rec.begin()
        rec.append(kind="prompt", text=f"问{i}")
        rec.append(kind="tool_use", tool="Read", text="a.py")
        rec.append(kind="text", text=f"答{i}")
    # limit=4:最新4条 = 轮2尾部(tool+text) + 轮3 全部 → 轮2 是残轮
    r = client.get(f"/api/sessions/{s.id}/turns", params={"limit": 4}).json()
    prompts = [b["prompt"] for b in r["blocks"]]
    assert prompts == ["问2"], f"残轮不得出块: {prompts}"
    assert r["oldest_seq"] is not None  # 游标=窗口真实起点
    r2 = client.get(f"/api/sessions/{s.id}/turns",
                    params={"limit": 4, "before_seq": r["oldest_seq"]}).json()
    # 翻页窗口(2-5)里轮0 也是残轮被裁,首块=完整的轮1;再翻一页到问0
    assert r2["blocks"][0]["prompt"] == "问1"
    r3 = client.get(f"/api/sessions/{s.id}/turns",
                    params={"limit": 4, "before_seq": r2["oldest_seq"]}).json()
    assert r3["blocks"][0]["prompt"] == "问0"  # 翻到底拉回最早完整轮


def test_后台轮被取消_半途轮落中断标记(env):
    """取消路径留痕(P4 语义:HTTP 已受理返回,取消来自关停/任务取消而非
    客户端断开):prompt 已落账但执行被中断时,轮尾补"发送方中断"标记——
    不留'发了没下文'的僵尸轮(pw 自测实报)。"""
    client, st, fake, project, _engine = env
    fake.error = asyncio.CancelledError()  # run 抛取消:后台轮走取消分支
    r = client.post("/api/chat", json={"project_id": project.id, "text": "将被中断"})
    assert r.status_code == 200  # 受理不受影响
    _drain(st)
    cur = st.sessions.current_of(project.id)
    evs = st.turn_events.events_of(cur.id)
    kinds = [(e.kind, e.text) for e in evs]
    assert ("prompt", "将被中断") in kinds
    assert any(k == "text" and "发送方中断" in t for k, t in kinds), kinds


def test_删除会话_全清链路(env):
    client, st, _fake, project, engine = env
    cur = st.sessions.ensure_current(project.id, "垃圾线")
    st.sessions.save_cc_session(cur.id, "cc-garbage")
    keep = st.sessions.create(project.id, "保留线")
    st.sessions.save_cc_session(keep.id, "cc-keep")
    with Session(engine) as db:  # 种该线流水,验级联(轮事件 store 级已测)
        db.add(MessageRecordRow(direction="in", sender="wxid_t", text="hi", session_id=cur.id))
        db.add(MessageRecordRow(direction="out", sender="wxid_t", text="ok", session_id=keep.id))
        db.commit()
    deleted: list[str] = []
    st.delete_transcript = deleted.append  # 组装根代持的转录删除替身

    r = client.delete(f"/api/sessions/{cur.id}")
    assert r.status_code == 200 and r.json() == {"ok": True}
    assert st.sessions.get(cur.id) is None
    assert st.sessions.get(keep.id) is not None
    assert st.sessions.current_of(project.id) is None  # 指针指向被删线 → 置空
    assert deleted == ["cc-garbage"]  # 转录物理删,保留线不动
    assert _fake.closed_sids == ["cc-garbage"]  # 池进程收口(防 --resume 复活)
    with Session(engine) as db:
        assert db.query(MessageRecordRow).filter_by(session_id=cur.id).count() == 0
        assert db.query(MessageRecordRow).filter_by(session_id=keep.id).count() == 1
    assert client.delete("/api/sessions/9999").status_code == 404


def test_删除忙线会话_409(env):
    client, st, fake, project, _engine = env
    s = st.sessions.ensure_current(project.id, "忙线")
    st.sessions.save_cc_session(s.id, "cc-busy")
    fake.busy_sids = {"cc-busy"}

    assert client.delete(f"/api/sessions/{s.id}").status_code == 409
    assert st.sessions.get(s.id) is not None  # 未删
    assert fake.closed_sids == []  # 未收口


def test_chat_compact指令_走runner不入CC正文(env):
    client, st, fake, project, _engine = env
    s = st.sessions.ensure_current(project.id, "长线")
    st.sessions.save_cc_session(s.id, "cc-long")

    r = client.post("/api/chat", json={"project_id": project.id, "text": "/compact"})
    assert r.status_code == 200
    assert "已压缩" in r.json()["reply"]
    # 锚点/工作区/模型(目录空 → env 默认,ADR-014 D1 同款解析)
    assert fake.compacts == [("cc-long", project.cwd, "env-model")]
    assert fake.calls == []  # 斜杠没进 CC 正文


def test_chat_compact模型_会话已选用该别名(env):
    """web 链 compact 模型 = 该会话普通轮同款解析:会话已选优先。"""
    client, st, fake, project, _engine = env
    st.models.create(ModelEntry(
        alias="m-fast", litellm_model="openai/m-fast"))
    s = st.sessions.ensure_current(project.id, "快线")
    st.sessions.save_cc_session(s.id, "cc-fast")
    st.sessions.set_model(s.id, "m-fast")

    r = client.post("/api/chat", json={"project_id": project.id, "text": "/compact"})
    assert r.status_code == 200
    assert fake.compacts[-1][2] == "m-fast"


def test_chat_compact指令_新线无需压缩(env):
    client, _st, fake, project, _engine = env
    r = client.post("/api/chat", json={"project_id": project.id, "text": "/compact"})
    assert r.status_code == 200
    assert "无需压缩" in r.json()["reply"]
    assert fake.compacts == []


@pytest.mark.parametrize("cmd", ["/切换", "/项目", "/新会话", "/会话", "/模型", "/改名"])
def test_chat微信指令_网页端给引导不报错(env, cmd):
    # 微信专属指令在 web 端不再 422「指令解析后为空」,改回温和引导
    client, _st, fake, project, _engine = env
    r = client.post("/api/chat", json={"project_id": project.id, "text": cmd})
    assert r.status_code == 200
    assert "微信端指令" in r.json()["reply"]
    assert cmd in r.json()["reply"]  # 引导里点名用户敲的那条指令
    assert fake.calls == []  # 不进 CC 正文


def test_chat微信指令_带参数同样引导(env):
    client, _st, fake, project, _engine = env
    r = client.post("/api/chat", json={"project_id": project.id, "text": "/模型 2"})
    assert r.status_code == 200
    assert "微信端指令" in r.json()["reply"]
    assert fake.calls == []


def test_chat_plan裸指令_维持422(env):
    # /plan 在 web 端有专属通道(前端正则拦有参的),裸指令维持现状不接管
    client, _st, _fake, project, _engine = env
    r = client.post("/api/chat", json={"project_id": project.id, "text": "/plan"})
    assert r.status_code == 422


def test_chat未知斜杠_照旧透传(env):
    # 引导只认微信专属指令:未知斜杠仍是正文,照旧进 CC
    client, st, fake, project, _engine = env
    r = client.post("/api/chat", json={"project_id": project.id, "text": "/foo 干活"})
    assert r.status_code == 200
    _drain(st)
    assert fake.calls  # 进了 CC


def test_rewind端点_回滚成功(env):
    # 转录造在 transcript_path(项目 cwd, sid) 的真实落点,两轮人机各一行
    client, st, fake, project, _engine = env
    import json as _j

    from infrastructure.transcript import transcript_path
    sess = st.sessions.create(project.id, "回滚线")
    sid = "rewind-sid-01"
    st.sessions.save_cc_session(sess.id, sid)
    p = transcript_path(Path(project.cwd), sid)
    p.parent.mkdir(parents=True, exist_ok=True)
    lines = []
    for i in range(2):
        lines.append({"type": "user", "message": {"content": f"m{i}"}})
        lines.append({"type": "assistant", "message": {"content": f"r{i}"}})
    p.write_text("\n".join(_j.dumps(x, ensure_ascii=False) for x in lines) + "\n",
                 encoding="utf-8")
    try:
        r = client.post(f"/api/sessions/{sess.id}/rewind", json={"turn_no": 2})
        assert r.status_code == 200 and "已回滚" in r.json()["message"]
        assert sid in fake.closed_sids  # 先停笔:池进程被 close_session
    finally:
        p.unlink(missing_ok=True)
        for bak in p.parent.glob(f"{p.stem}.rewind-*.bak"):
            bak.unlink(missing_ok=True)


def test_rewind端点_无锚点409(env):
    client, st, _fake, project, _engine = env
    sess = st.sessions.create(project.id, "回滚线2")
    r = client.post(f"/api/sessions/{sess.id}/rewind", json={"turn_no": 1})
    assert r.status_code in (404, 409)  # 无转录/无锚点即 409/404,不 500


def test_rewind端点_转录缺失409(env):
    # 有锚点但转录文件不在:RewindError → 409 detail 带原因
    client, st, _fake, project, _engine = env
    sess = st.sessions.create(project.id, "回滚线3")
    st.sessions.save_cc_session(sess.id, "rewind-no-file")
    r = client.post(f"/api/sessions/{sess.id}/rewind", json={"turn_no": 1})
    assert r.status_code == 409
    assert "转录不存在" in r.json()["detail"]


def test_turns_回滚留痕不渲染(env):
    """rewind 事件只落账不进视图:整轮只剩留痕时空壳不出块(会被当执行中),
    混合轮里留痕也不多渲染一步。"""
    client, st, _fake, project, _engine = env
    s = st.sessions.ensure_current(project.id, "回滚留痕线")
    rec = st.turn_events.recorder_for(s.id)
    rec.begin()
    rec.append(kind="prompt", text="问1")
    rec.append(kind="text", text="答1")
    rec.begin()  # 第2轮被回滚,只剩留痕
    rec.append(kind="rewind", text="已回滚到第 2 条消息之前")
    rec.begin()
    rec.append(kind="prompt", text="问3")
    rec.append(kind="text", text="答3")

    blocks = client.get(f"/api/sessions/{s.id}/turns").json()["blocks"]
    prompts = [b.get("prompt") for b in blocks]
    assert prompts == ["问1", "问3"]  # 空壳轮没出块,混合无多步
    steps = [s_ for b in blocks for s_ in b.get("steps", [])]
    assert not any("已回滚" in (s_.get("text") or "") for s_ in steps)


def test_chat_回滚指令_网页端引导不报错(env):
    client, _st, fake, project, _ = env
    r = client.post("/api/chat", json={"project_id": project.id, "text": "/rewind"})
    assert r.status_code == 200
    assert "长按" in r.json()["reply"] and "回滚到此刻" in r.json()["reply"]
    assert fake.calls == []


def test_删除项目_会话流水目录全清(env, tmp_path):
    """硬删:项目行+会话+事件+磁盘目录;转录文件随之收口。"""
    client, st, fake, _p, _e = env
    p = st.projects.create("web", "待删项目")
    s = st.sessions.ensure_current(p.id, "线一")
    st.sessions.save_cc_session(s.id, "del-cc-1")
    cwd = Path(p.cwd)
    assert cwd.is_dir()
    (cwd / "uploads").mkdir(exist_ok=True)
    (cwd / "uploads" / "f.txt").write_text("x", encoding="utf-8")

    r = client.delete(f"/api/projects/{p.id}")
    assert r.status_code == 200, r.text
    assert fake.closed_sids == ["del-cc-1"]  # 池进程收口
    assert not cwd.exists()  # 目录已清
    assert st.sessions.get(s.id) is None  # 会话行已删(turns 端点空项目回空块,不作判据)
    names = [x["name"] for x in client.get("/api/projects").json()]
    assert "待删项目" not in names


def test_删除项目_当前项目拒绝(env):
    """sender 的 current 项目是通道命根(p1 之于微信),409 防呆。"""
    from sqlalchemy.orm import Session as SASession

    from infrastructure.repositories import SenderStateRow
    client, st, _fake, _p, engine = env
    p = st.projects.create("victim", "现役")
    with SASession(engine) as s:
        s.add(SenderStateRow(sender="victim", current_project_id=p.id))
        s.commit()
    r = client.delete(f"/api/projects/{p.id}")
    assert r.status_code == 409 and "使用中" in r.json()["detail"]


def test_删除项目_忙线与不存在(env):
    client, st, fake, _p, _e = env
    p = st.projects.create("web", "忙项目")
    s = st.sessions.ensure_current(p.id)
    st.sessions.save_cc_session(s.id, "busy-cc")
    fake.busy_sids.add("busy-cc")
    assert client.delete(f"/api/projects/{p.id}").status_code == 409
    fake.busy_sids.clear()
    assert client.delete("/api/projects/9999").status_code == 404


def test_turns空壳死轮不出块_正在跑的保留(env):
    """关停自愈重投的残影(仅 prompt 无后续)停摆超时即整轮不出;
    刚发起的轮(时间未到)照常出块转圈。"""
    client, st, _fake, project, engine = env
    from sqlalchemy import text as sql
    s = st.sessions.ensure_current(project.id, "线")
    rec = st.turn_events.recorder_for(s.id)
    rec.begin()
    rec.append(kind="prompt", text="被打断的话")
    rec.begin()
    rec.append(kind="prompt", text="正在跑的")
    with engine.begin() as conn:  # 回拨第一轮:一小时前
        conn.execute(sql(
            "UPDATE turn_event SET created_at = datetime('now','-1 hour')"
            " WHERE text='被打断的话'"))
    prompts = [b["prompt"] for b in
               client.get(f"/api/sessions/{s.id}/turns").json()["blocks"]]
    assert "被打断的话" not in prompts  # 空壳死轮:不出块
    assert "正在跑的" in prompts  # 时间未到:照常出块(执行中)


def test_turns空壳轮_忙线时不判死(env):
    """线锚点池忙(排队/冷启动也可能只有 prompt)——不判死,轮保留。"""
    client, st, fake, project, engine = env
    from sqlalchemy import text as sql
    s = st.sessions.ensure_current(project.id, "线")
    st.sessions.save_cc_session(s.id, "cc-busy", "t")
    fake.busy_sids.add("cc-busy")
    rec = st.turn_events.recorder_for(s.id)
    rec.begin()
    rec.append(kind="prompt", text="排队中的话")
    with engine.begin() as conn:
        conn.execute(sql(
            "UPDATE turn_event SET created_at = datetime('now','-1 hour')"))
    prompts = [b["prompt"] for b in
               client.get(f"/api/sessions/{s.id}/turns").json()["blocks"]]
    assert "排队中的话" in prompts  # 忙线:不判死


def test_turns死轮标已中断_不再装执行中(env):
    """有过程无回复的停摆轮(reply 置 ⏹ 文本),不显示转圈假象。"""
    client, st, _fake, project, engine = env
    from sqlalchemy import text as sql
    s = st.sessions.ensure_current(project.id, "线")
    rec = st.turn_events.recorder_for(s.id)
    rec.begin()
    rec.append(kind="prompt", text="干活到一半被重启")
    rec.append(kind="tool_use", tool="Bash", text="跑了些命令", payload="{}")
    rec.flush()  # P1-7:工具事件批量缓冲,视图断言前显式清盘
    with engine.begin() as conn:
        conn.execute(sql(
            "UPDATE turn_event SET created_at = datetime('now','-1 hour')"))
    blocks = client.get(f"/api/sessions/{s.id}/turns").json()["blocks"]
    assert len(blocks) == 1 and blocks[0]["steps"]  # 过程保留可查
    assert "⏹" in blocks[0]["reply"]  # 标已中断,不装执行中


def test_im_busy_快照口_无挂载时安全空(env):
    """未装配(单测 app)返回 busy=False——端点不因缺 lanes 炸。"""
    client, _st, _f, _p, _e = env
    r = client.get("/api/im-busy")
    assert r.status_code == 200 and r.json()["busy"] is False


def test_im_busy_在途任务报忙(env):
    client, st, _f, _project, _e = env
    st.im_lanes = type("L", (), {"snapshot": lambda self: [
        {"sender": "wxid_a", "text": "帮我查个东西", "running": True, "queued": 1, "sec": 12.3},
        {"sender": "wxid_b", "text": "", "running": False, "queued": 2, "sec": 0},
    ]})()
    d = client.get("/api/im-busy").json()
    assert d["busy"] is True  # 有 sender 在执行即忙(排队不计)
    assert d["running"][0]["sender"] == "wxid_a"


def test_chat急停强杀_受理200_停止说明落账上屏(env):
    """web 端在途被停止钮强杀(P4 行为变化):HTTP 早已受理返回;⏹ 温和说明
    改走事件账本——turns 回复位即 ⏹ 文本,轮终态 done,不吓人也不装执行中。"""
    from application.ports import ClaudeFatalError
    client, st, fake, project, _e = env
    fake.error = ClaudeFatalError(
        "⏹ 本轮已停止(停止按钮或服务重启)——对话历史已保存,重发任务即可继续")
    r = client.post("/api/chat",
                    json={"project_id": project.id, "text": "干活"})
    assert r.status_code == 200 and r.json()["async_"] is True
    _drain(st)
    cur = st.sessions.current_of(project.id)
    b = client.get(f"/api/sessions/{cur.id}/turns").json()["blocks"][0]
    assert b["reply"].startswith("⏹") and b["state"] == "done"


def test_chat其他执行失败_落账error带原因(env):
    """P4 行为变化:HTTP 不再 502(早已受理);失败原因进 error 事件与提交行。"""
    from application.ports import ClaudeExecutionError
    client, st, fake, project, _e = env
    fake.error = ClaudeExecutionError("boom")
    r = client.post("/api/chat",
                    json={"project_id": project.id, "text": "干活"})
    assert r.status_code == 200 and r.json()["async_"] is True
    _drain(st)
    cur = st.sessions.current_of(project.id)
    evs = st.turn_events.events_of(cur.id)
    assert any(e.kind == "error" and "boom" in e.text for e in evs)
    assert st.message_submissions.list_of(cur.id)[-1].state == "settled"


def test_turns附件结构化透出_时间线缩略图数据源(env):
    """ADR-009 修正:web 链 prompt 事件 payload 塞附件 JSON,turns 透出
    attachments 字段——前端不再靠文本提取(原实现提取恒空,用户实报)。"""
    client, st, _fake, project, _e = env
    s = st.sessions.ensure_current(project.id, "线")
    rec = st.turn_events.recorder_for(s.id)
    rec.begin()
    rec.append(kind="prompt", text="看图", payload='{"attachments": ["/w/p1/uploads/a.png"]}')
    rec.append(kind="text", text="好")
    blocks = client.get(f"/api/sessions/{s.id}/turns").json()["blocks"]
    by_prompt = {b["prompt"]: b for b in blocks}
    assert by_prompt["看图"]["attachments"] == ["/w/p1/uploads/a.png"]
    # 旧轮(payload 是纯文本)安全降级:空附件不炸
    rec.begin()
    rec.append(kind="prompt", text="旧格式", payload="旧格式")
    rec.append(kind="text", text="好")
    blocks = client.get(f"/api/sessions/{s.id}/turns").json()["blocks"]
    assert {b["prompt"]: b for b in blocks}["旧格式"]["attachments"] == []


def test_turns脏payload不打断时间线(env):
    """P0 回归(用户实报 turns 500):payload 为 JSON 数组/数字/垃圾串时,
    附件解析静默降级,时间线照常返回。"""
    client, st, _fake, project, _e = env
    s = st.sessions.ensure_current(project.id, "线")
    rec = st.turn_events.recorder_for(s.id)
    for payload in ('["a","b"]', "123", "垃圾串", '{"attachments": "不是列表"}'):
        rec.begin()
        rec.append(kind="prompt", text=f"轮{payload}", payload=payload)
        rec.append(kind="text", text="答")
    r = client.get(f"/api/sessions/{s.id}/turns")
    assert r.status_code == 200
    assert all(b["attachments"] == [] for b in r.json()["blocks"])


def test_chat生成msg_uuid_prompt事件与runner同值(env):
    """P0 S1:web 链在锚 prompt 事件时生成 uuid4,并同值传给 runner——
    stdin 随行进 CC,result 的 user_message_uuids 回显才有对账基准。"""
    from uuid import UUID

    client, st, fake, project, _e = env
    s = st.sessions.ensure_current(project.id, "线")
    r = client.post("/api/chat",
                    json={"project_id": project.id, "session_id": s.id, "text": "对账"})
    assert r.status_code == 200
    _drain(st)
    mu = fake.calls[-1]["msg_uuid"]
    assert mu and UUID(mu).version == 4  # 合法 uuid4(不是写死的哨兵值)
    # prompt 事件行存的正是它:对账 = 事件列 ↔ result 回显数组
    prompts = [e for e in st.turn_events.events_of(s.id) if e.kind == "prompt"]
    assert prompts[-1].msg_uuid == mu


def test_turns透出absorbed_uuids与item_class(env):
    """P0 S2:块级 absorbed_uuids(result 事件的回显数组,没有则空列表)、
    步骤级 item_class(纯函数按工具名派生,不落库)。"""
    client, st, _fake, project, _e = env
    s = st.sessions.ensure_current(project.id, "对账线")
    rec = st.turn_events.recorder_for(s.id)
    rec.begin()
    rec.append(kind="prompt", text="跑任务", msg_uuid="u-1")
    for tool in ("Bash", "Edit", "Agent", "ExitPlanMode", "WebSearch", "TodoWrite"):
        rec.append(kind="tool_use", tool=tool, text="x")
    rec.append(kind="thinking", text="想")  # 无 tool:thinking 步骤天然 other
    rec.append(kind="result", text="完", absorbed_uuids='["u-1", "u-2"]')
    rec.flush()
    b = client.get(f"/api/sessions/{s.id}/turns").json()["blocks"][0]
    assert b["absorbed_uuids"] == ["u-1", "u-2"]
    got = [(stp["tool"], stp["item_class"]) for stp in b["steps"]]
    assert got == [("Bash", "command_execution"), ("Edit", "file_change"),
                   ("Agent", "subagent"), ("ExitPlanMode", "approval"),
                   ("WebSearch", "search"), ("TodoWrite", "other"),
                   ("", "other")]

    # 旧会话(无 uuid 数据):空列表 / other,而不是缺键或 500
    p2 = st.projects.create("wxid_t", "旧项目")
    s2 = st.sessions.ensure_current(p2.id, "旧线")
    rec2 = st.turn_events.recorder_for(s2.id)
    _seed_turns(rec2, [("prompt", "旧问"), ("thinking", "旧想"), ("result", "旧答")])
    b2 = client.get(f"/api/sessions/{s2.id}/turns").json()["blocks"][0]
    assert b2["absorbed_uuids"] == []
    assert b2["steps"][0]["item_class"] == "other"


def test_turns轮级diff汇总_changed_files(env):
    """P3 S1:扫该轮 file_change 的 tool_use 步骤,从 payload 解析 {path, op}——
    去重按出现序(同文件后到操作覆盖)、脏 payload 静默跳过不打断时间线、
    无文件改动/旧轮给空列表(增强字段纪律,同 attachments/absorbed_uuids)。"""
    client, st, _fake, project, _e = env
    s = st.sessions.ensure_current(project.id, "线")
    rec = st.turn_events.recorder_for(s.id)
    rec.begin()
    rec.append(kind="prompt", text="改文件")
    # 真实落账形态:payload 是整个 tool_use 块的 JSON,入参在 input 下
    for tool, payload in (
        ("Edit", '{"type": "tool_use", "name": "Edit", "input": {"file_path": "/w/a.py"}}'),
        ("Edit", '{"input": {"file_path": "/w/b.py"}}'),
        ("Write", '{"input": {"file_path": "/w/a.py"}}'),  # 同文件:后到操作覆盖
        ("MultiEdit", '{"input": {"file_path": "/w/c.py", "edits": []}}'),
        ("NotebookEdit", '{"input": {"notebook_path": "/w/n.ipynb"}}'),
        # 脏 payload:不打断时间线,也不进汇总
        ("Edit", "垃圾串"),
        ("Edit", '["a", "b"]'),
        ("Edit", '{"input": "不是dict"}'),
        ("Edit", '{"input": {"file_path": 123}}'),
        ("Edit", '{"input": {}}'),
        ("Bash", '{"input": {"file_path": "/w/不该进.py", "command": "cat x"}}'),  # 非文件类
    ):
        rec.append(kind="tool_use", tool=tool, payload=payload)
    rec.append(kind="result", text="完")
    rec.flush()
    blocks = client.get(f"/api/sessions/{s.id}/turns").json()["blocks"]
    b = {x["prompt"]: x for x in blocks}["改文件"]
    # 行数字段是附加契约(见每轮更改用例),这里只验去重、顺序与操作覆盖
    assert [(f["path"], f["op"]) for f in b["changed_files"]] == [
        ("/w/a.py", "Write"),
        ("/w/b.py", "Edit"),
        ("/w/c.py", "MultiEdit"),
        ("/w/n.ipynb", "NotebookEdit"),
    ]
    assert len(b["steps"]) == 11  # 步骤条不受汇总影响

    # 无文件改动的轮:空列表
    rec.begin()
    rec.append(kind="prompt", text="纯聊")
    rec.append(kind="thinking", text="想")
    rec.append(kind="text", text="答")
    rec.flush()
    blocks = client.get(f"/api/sessions/{s.id}/turns").json()["blocks"]
    assert {x["prompt"]: x for x in blocks}["纯聊"]["changed_files"] == []


def test_turns轮级diff汇总_超50截断(env):
    """50 个之后的不同路径不再进列表(封顶保序)。"""
    client, st, _fake, project, _e = env
    s = st.sessions.ensure_current(project.id, "线")
    rec = st.turn_events.recorder_for(s.id)
    rec.begin()
    rec.append(kind="prompt", text="大改")
    for i in range(55):
        rec.append(kind="tool_use", tool="Edit",
                   payload=json.dumps({"input": {"file_path": f"/w/f{i:02d}.py"}}))
    rec.append(kind="result", text="完")
    rec.flush()
    b = client.get(f"/api/sessions/{s.id}/turns").json()["blocks"][0]
    assert [f["path"] for f in b["changed_files"]] == [f"/w/f{i:02d}.py" for i in range(50)]
    assert all(f["op"] == "Edit" for f in b["changed_files"])


def test_会话资源端点_活动采样空闲给最近值(env, monkeypatch):
    """资源监测:pid 在→采样(记忆);池回收→last(空闲态)。"""
    from sqlalchemy import text as sql

    import infrastructure.cc_resources as cr
    client, st, _fake, project, engine = env
    s = st.sessions.ensure_current(project.id, "线")
    with engine.begin() as c:
        c.execute(sql("UPDATE chat_session SET cc_session_id='cc-res-1' WHERE id=:i"),
                  {"i": s.id})

    calls = []
    def fake_sample(pid, **kw):
        return (calls.append(pid) or
            {"cpu_pct": 9.5, "rss_mb": 100.0,
             "procs": [{"pid": pid, "cmd": "claude", "cpu": 9.5, "mem_mb": 100.0}]})
    client.app.state.cc_resources = cr  # 组装根同款注入
    monkeypatch.setattr(cr, "sample_tree", fake_sample)
    cr._LAST.clear()
    client.app.state.cc_session_pid = lambda cc: 4321 if cc == "cc-res-1" else None

    r = client.get(f"/api/sessions/{s.id}/resources")
    assert r.status_code == 200 and r.json()["active"] is True and calls == [4321]

    client.app.state.cc_session_pid = lambda cc: None  # 池回收 → 空闲态
    r2 = client.get(f"/api/sessions/{s.id}/resources")
    body = r2.json()
    assert body["active"] is False and body["last"]["cpu_pct"] == 9.5


# ---- 会话三模式(docs/specs/2026-11-11-session-modes-design) ----------------

def test_PATCH会话模式_三态与422(env):
    client, state, _fake, project, _engine = env
    s = state.sessions.create(project.id, "模式线")
    r = client.patch(f"/api/sessions/{s.id}", json={"permission_mode": "plan"})
    assert r.status_code == 200 and r.json()["permission_mode"] == "plan"
    r = client.patch(f"/api/sessions/{s.id}", json={"permission_mode": None})
    assert r.status_code == 200 and r.json()["permission_mode"] is None  # null=回auto
    r = client.patch(f"/api/sessions/{s.id}", json={"permission_mode": "yolo"})
    assert r.status_code == 422  # 非法值拒绝,不静默兜底


def test_chat按会话模式传permission_mode(env):
    client, st, fake, project, _engine = env
    s = st.sessions.create(project.id, "模式线")
    st.sessions.set_current(project.id, s.id)
    client.post("/api/chat", json={"project_id": project.id, "text": "先干一个"})
    _drain(st)
    assert fake.calls[-1]["permission_mode"] == "bypassPermissions"  # auto=热修基线
    client.patch(f"/api/sessions/{s.id}", json={"permission_mode": "plan"})
    r = client.post("/api/chat", json={"project_id": project.id, "text": "建个文件"})
    assert r.status_code == 200
    _drain(st)
    assert fake.calls[-1]["permission_mode"] == "plan"  # plan 线:只读调研
    client.patch(f"/api/sessions/{s.id}", json={"permission_mode": "bypass"})
    client.post("/api/chat", json={"project_id": project.id, "text": "再建一个"})
    _drain(st)
    assert fake.calls[-1]["permission_mode"] == "bypassPermissions"
    client.patch(f"/api/sessions/{s.id}", json={"permission_mode": None})
    client.post("/api/chat", json={"project_id": project.id, "text": "又建一个"})
    _drain(st)
    assert fake.calls[-1]["permission_mode"] == "bypassPermissions"  # null=auto


def test_chat方案模式轮_异步落待审_经查询口取回(env):
    """P4 行为变化:方案模式轮也异步——plan_id 不再随 HTTP 返回,待审方案经
    /api/chat/pending-plan 轮询取回(前端挂卡的替代通道)。"""
    client, state, _fake, project, _engine = env
    s = state.sessions.create(project.id, "模式线")
    state.sessions.set_current(project.id, s.id)
    client.patch(f"/api/sessions/{s.id}", json={"permission_mode": "plan"})
    r = client.post("/api/chat", json={"project_id": project.id, "text": "建个文件"})
    body = r.json()
    assert body["async_"] is True and body["plan_id"] is None
    _drain(state)
    got = client.get("/api/chat/pending-plan").json()
    assert got is not None and got["status"] == "pending"
    plan = state.plans.get(got["id"])
    assert plan.status == "pending" and plan.plan_text.startswith("好的:")


# ---------------------------------------------------------------- 轮次状态如实标注
# 契约:state ∈ {running, queued, done}(2026-11-30 用户实报:发送按钮已停,
# 界面仍转圈)。start = 轮交给 CC 的留痕;error 落回复位;窗口不裁在跑/排队的轮。

_STOP_MSG = "⏹ 本轮已停止(停止按钮或服务重启)——对话历史已保存,重发任务即可继续"


def _states(client, sid: int, **params) -> list[str]:
    return [b["state"] for b in client.get(
        f"/api/sessions/{sid}/turns", params=params).json()["blocks"]]


def _backdate(engine, delta: str, text: str | None = None) -> None:
    """把事件的 created_at 回拨(SQLite UTC naive,与账本同口径);text 为空回拨全部。"""
    from sqlalchemy import text as sql
    with engine.begin() as conn:
        conn.execute(sql(
            "UPDATE turn_event SET created_at = datetime('now', :d)"
            + (" WHERE text = :t" if text is not None else "")),
            {"d": delta, "t": text})


def test_turns_state_终态轮一律done_有result或有error或历史轮(env):
    """成功(result)、失败/被停(error)、改动前没有 start 的历史轮(只有 text)
    都是 done——界面不许再对它们转圈。"""
    client, st, _fake, project, _e = env
    s = st.sessions.ensure_current(project.id, "线")
    _seed_turns(st.turn_events.recorder_for(s.id),
                [("prompt", "问1"), ("start", ""), ("text", "答1"), ("result", "答1")],
                [("prompt", "问2"), ("start", ""), ("error", _STOP_MSG)],
                [("prompt", "问3"), ("thinking", "想"), ("text", "答3")])
    assert _states(client, s.id) == ["done", "done", "done"]


def test_turns_error落到回复位_仍留steps_无result以结局为准(env):
    """被打断/失败的轮只有 error 没有回复:此前要等 180 秒死轮甄别才标
    「已中断」,且文案不贴切。现在 error 立刻进回复位;steps 照旧留 error
    (前端靠它认失败/被停止的结局)。"""
    client, st, _fake, project, _e = env
    s = st.sessions.ensure_current(project.id, "线")
    _seed_turns(st.turn_events.recorder_for(s.id),
                [("prompt", "问"), ("start", ""), ("text", "写到一半的话"), ("error", _STOP_MSG)])
    blocks = client.get(f"/api/sessions/{s.id}/turns").json()["blocks"]
    b = blocks[0]
    assert b["reply"] == _STOP_MSG, "即使之前有过阶段性 text,也以结局为准"
    err = next(e for e in st.turn_events.events_of(s.id) if e.kind == "error")
    assert b["reply_at"] == to_display(err.created_at, "%Y-%m-%dT%H:%M:%S+08:00")
    assert ("error", _STOP_MSG) in [(s_["kind"], s_["text"]) for s_ in b["steps"]]
    assert b["state"] == "done"


def test_turns_error之后又有result_回复以result为准(env):
    """发送方中断后池里 CC 仍可能跑完:result 才是真回复,error 只留 steps。"""
    client, st, _fake, project, _e = env
    s = st.sessions.ensure_current(project.id, "线")
    rec = st.turn_events.recorder_for(s.id)
    rec.begin()
    rec.append(kind="prompt", text="问")
    rec.append(kind="start")
    rec.append(kind="text", text="⏹ 发送方中断,本轮已取消")
    rec.append(kind="error", text="⏹ 发送方中断,本轮已取消")
    rec.append(kind="result", text="真实回复",
               payload=json.dumps({"type": "result", "result": "真实回复"}))
    b = client.get(f"/api/sessions/{s.id}/turns").json()["blocks"][0]
    assert b["reply"] == "真实回复"
    assert "error" in [s_["kind"] for s_ in b["steps"]]
    assert b["state"] == "done"


def test_turns_error之后result之前又有阶段性text_回复位仍是结局(env):
    """发送方中断后池里 CC 还在跑、还会吐字:没到 result 之前回复位仍是
    结局(error),不能被后来的阶段性 text 顶掉——否则界面又像在正常回复。"""
    client, st, _fake, project, _e = env
    s = st.sessions.ensure_current(project.id, "线")
    _seed_turns(st.turn_events.recorder_for(s.id),
                [("prompt", "问"), ("start", ""), ("error", _STOP_MSG), ("text", "CC 还在吐的字")])
    b = client.get(f"/api/sessions/{s.id}/turns").json()["blocks"][0]
    assert b["reply"] == _STOP_MSG and b["state"] == "done"


def test_turns_start只是状态依据_不进步骤(env):
    """start 不进 steps:步骤条里不该多出一行。"""
    client, st, _fake, project, _e = env
    s = st.sessions.ensure_current(project.id, "线")
    _seed_turns(st.turn_events.recorder_for(s.id),
                [("prompt", "问"), ("start", ""), ("thinking", "想"),
                 ("tool_use", "a.py"), ("text", "答"), ("result", "答")])
    b = client.get(f"/api/sessions/{s.id}/turns").json()["blocks"][0]
    assert [s_["kind"] for s_ in b["steps"]] == ["thinking", "tool_use", "text"]


def test_turns_should_keep_every_text_as_step_in_order(env):
    """中途说的话按原序全部进步骤,不再被后一句覆盖;回复位仍是结局。"""
    client, st, _fake, project, _e = env
    s = st.sessions.ensure_current(project.id, "线")
    # 不落 result:_seed_turns 的 payload 是 "{}",result 会把回复位置空;
    # 这里要看的是「最后一个 text 胜出」
    _seed_turns(st.turn_events.recorder_for(s.id),
                [("prompt", "问"), ("text", "先复现"), ("tool_use", "ls"),
                 ("tool_result", "ok"), ("text", "根因确认")])
    b = client.get(f"/api/sessions/{s.id}/turns").json()["blocks"][0]
    assert [x["kind"] for x in b["steps"]] == ["text", "tool_use", "tool_result", "text"]
    assert [x["text"] for x in b["steps"] if x["kind"] == "text"] == ["先复现", "根因确认"]
    assert b["reply"] == "根因确认"


def test_turns_should_not_resend_payload_when_text_step(env):
    """text 步骤的正文就在 text 里;原始块 JSON(回答那条可上万字)不再随每次推送重复下发。"""
    client, st, _fake, project, _e = env
    s = st.sessions.ensure_current(project.id, "线")
    _seed_turns(st.turn_events.recorder_for(s.id),
                [("prompt", "问"), ("text", "先复现"), ("result", "先复现")])
    b = client.get(f"/api/sessions/{s.id}/turns").json()["blocks"][0]
    assert [(x["kind"], x["payload"]) for x in b["steps"]] == [("text", "")]


def _seed_raw(rec, *events: tuple[str, ...]) -> None:
    """落一轮自定义 payload 的事件 (kind, tool, payload[, text])。

    _seed_turns 一律写 "{}",测不到从 payload 派生的字段。
    """
    rec.begin()
    rec.append(kind="prompt", text="问", payload="{}")
    for kind, tool, payload, *rest in events:
        rec.append(kind=kind, tool=tool, text=rest[0] if rest else "", payload=payload)
    rec.flush()


# ---- 每轮更改:改动文件清单带增删行数(CC 补丁精确,无补丁按入参估算) ----
def _use(ref: str, tool: str, **inp: object) -> tuple[str, str, str]:
    block = {"type": "tool_use", "id": ref, "name": tool, "input": inp}
    return ("tool_use", tool, json.dumps(block))


def _result(ref: str, text: str = "ok") -> tuple[str, str, str, str]:
    body = {"tool_use_id": ref, "type": "tool_result", "content": text}
    return ("tool_result", "", json.dumps(body), text)


def _patch(ref: str, path: str, added: int, removed: int) -> tuple[str, str, str]:
    hunk = {"old_start": 1, "old_lines": removed, "new_start": 1, "new_lines": added,
            "lines": ["-x"] * removed + ["+y"] * added}
    body = {"ref": ref, "file_path": path, "kind": "update", "hunks": [hunk],
            "added": added, "removed": removed, "truncated": False}
    return ("edit_patch", "", json.dumps(body))


def _files(client, sid: int) -> list[dict]:
    return client.get(f"/api/sessions/{sid}/turns").json()["blocks"][0]["changed_files"]


def test_turns_should_count_lines_from_patch_when_patch_recorded(env):
    """有补丁就用补丁(精确);入参估算这里会得 +1 -1,断言要能区分两者。"""
    client, st, _fake, project, _e = env
    s = st.sessions.ensure_current(project.id, "线")
    _seed_raw(st.turn_events.recorder_for(s.id),
              _use("toolu_A", "Edit", file_path="/w/a.py", old_string="x", new_string="y"),
              _result("toolu_A"), _patch("toolu_A", "/w/a.py", 2, 1))
    assert _files(client, s.id) == [
        {"path": "/w/a.py", "op": "Edit", "added": 2, "removed": 1, "partial": False}]


def test_turns_should_estimate_edit_lines_when_patch_missing(env):
    client, st, _fake, project, _e = env
    s = st.sessions.ensure_current(project.id, "线")
    _seed_raw(st.turn_events.recorder_for(s.id),
              _use("toolu_A", "Edit", file_path="/w/a.py", old_string="a\nb\nc",
                   new_string="a\nB\nc\nd"),
              _result("toolu_A"))
    f = _files(client, s.id)[0]
    assert (f["added"], f["removed"], f["partial"]) == (2, 1, False)


def test_turns_should_count_created_file_lines_when_write_without_patch(env):
    client, st, _fake, project, _e = env
    s = st.sessions.ensure_current(project.id, "线")
    _seed_raw(st.turn_events.recorder_for(s.id),
              _use("toolu_W", "Write", file_path="/w/n.txt", content="1\n2\n3"),
              _result("toolu_W", "File created successfully at: /w/n.txt"))
    f = _files(client, s.id)[0]
    assert (f["added"], f["removed"], f["partial"]) == (3, 0, False)


def test_turns_should_mark_partial_when_write_overwrites_without_patch(env):
    """覆盖已有文件却没有补丁:删了几行算不出,标部分,不冒充精确。"""
    client, st, _fake, project, _e = env
    s = st.sessions.ensure_current(project.id, "线")
    _seed_raw(st.turn_events.recorder_for(s.id),
              _use("toolu_W", "Write", file_path="/w/n.txt", content="1\n2\n3"),
              _result("toolu_W", "The file /w/n.txt has been updated."))
    f = _files(client, s.id)[0]
    assert (f["added"], f["removed"], f["partial"]) == (3, 0, True)


def test_turns_should_sum_lines_when_same_file_edited_twice(env):
    client, st, _fake, project, _e = env
    s = st.sessions.ensure_current(project.id, "线")
    _seed_raw(st.turn_events.recorder_for(s.id),
              _use("toolu_A", "Edit", file_path="/w/a.py", old_string="x", new_string="y"),
              _result("toolu_A"), _patch("toolu_A", "/w/a.py", 2, 1),
              _use("toolu_B", "Edit", file_path="/w/a.py", old_string="p", new_string="q"),
              _result("toolu_B"), _patch("toolu_B", "/w/a.py", 1, 0))
    assert _files(client, s.id) == [
        {"path": "/w/a.py", "op": "Edit", "added": 3, "removed": 1, "partial": False}]


def test_turns_should_hide_edit_patch_from_steps(env):
    """补丁事件只是数据源,不是过程:不进步骤。"""
    client, st, _fake, project, _e = env
    s = st.sessions.ensure_current(project.id, "线")
    _seed_raw(st.turn_events.recorder_for(s.id),
              _use("toolu_A", "Edit", file_path="/w/a.py", old_string="x", new_string="y"),
              _result("toolu_A"), _patch("toolu_A", "/w/a.py", 2, 1))
    steps = client.get(f"/api/sessions/{s.id}/turns").json()["blocks"][0]["steps"]
    assert [x["kind"] for x in steps] == ["tool_use", "tool_result"]


def test_turns_should_expose_tool_ref_when_payload_has_ids(env):
    """调用与结果靠 ref 精确配对(并行调用时顺序不可靠)。"""
    client, st, _fake, project, _e = env
    s = st.sessions.ensure_current(project.id, "线")
    use = {"type": "tool_use", "id": "toolu_A", "name": "Bash", "input": {"command": "ls"}}
    result = {"tool_use_id": "toolu_A", "type": "tool_result", "content": "out"}
    _seed_raw(st.turn_events.recorder_for(s.id),
              ("tool_use", "Bash", json.dumps(use)), ("tool_result", "", json.dumps(result)))
    b = client.get(f"/api/sessions/{s.id}/turns").json()["blocks"][0]
    assert [x["ref"] for x in b["steps"]] == ["toolu_A", "toolu_A"]


def test_turns_should_extract_result_ref_when_payload_truncated(env):
    """超长输出落账时被截断成坏 JSON:id 在块开头,截断后仍要取得到。"""
    client, st, _fake, project, _e = env
    s = st.sessions.ensure_current(project.id, "线")
    cut = ('{"tool_use_id": "toolu_B", "type": "tool_result", "content": "' + "x" * 100
           + "…(payload 超限截断,原文 99999 字符)")
    _seed_raw(st.turn_events.recorder_for(s.id), ("tool_result", "", cut))
    b = client.get(f"/api/sessions/{s.id}/turns").json()["blocks"][0]
    assert b["steps"][0]["ref"] == "toolu_B"


def test_turns_should_flag_error_when_tool_result_failed(env):
    """失败的调用要能在界面上标出来:取 tool_result 块的 is_error。"""
    client, st, _fake, project, _e = env
    s = st.sessions.ensure_current(project.id, "线")
    failed = {"tool_use_id": "t1", "type": "tool_result", "content": "boom", "is_error": True}
    fine = {"tool_use_id": "t2", "type": "tool_result", "content": "ok"}
    _seed_raw(st.turn_events.recorder_for(s.id),
              ("tool_result", "", json.dumps(failed)), ("tool_result", "", json.dumps(fine)))
    b = client.get(f"/api/sessions/{s.id}/turns").json()["blocks"][0]
    assert [x["is_error"] for x in b["steps"]] == [True, False]


def test_turns_should_show_thinking_text_when_detail_requested(env):
    """思考正文在块的 thinking 字段里(text 列为空):详情给正文,不给带签名的原始 JSON。"""
    client, st, _fake, project, _e = env
    s = st.sessions.ensure_current(project.id, "线")
    block = {"type": "thinking", "thinking": "先想想内存", "signature": "sig"}
    _seed_raw(st.turn_events.recorder_for(s.id),
              ("thinking", "", json.dumps(block, ensure_ascii=False)))
    b = client.get(f"/api/sessions/{s.id}/turns").json()["blocks"][0]
    assert b["steps"][0]["payload"] == "先想想内存"


def test_turns_should_return_step_at_as_iso_millis(env):
    """步骤时刻到毫秒且带时区:分钟粒度算不出「思考了 7s」。"""
    client, st, _fake, project, _e = env
    s = st.sessions.ensure_current(project.id, "线")
    _seed_turns(st.turn_events.recorder_for(s.id),
                [("prompt", "问"), ("thinking", "想"), ("result", "答")])
    b = client.get(f"/api/sessions/{s.id}/turns").json()["blocks"][0]
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}\+08:00", b["steps"][0]["at"])


def test_turns_有start的轮在执行_只有prompt排在其后是排队中(env):
    """用户实报的纠正版:真正在跑的轮往往已有阶段性文字(像「已回复」),
    排队的那条只有 prompt——此前被反过来当成了执行中。"""
    client, st, _fake, project, _e = env
    s = st.sessions.ensure_current(project.id, "线")
    _seed_turns(st.turn_events.recorder_for(s.id),
                [("prompt", "问1"), ("start", ""), ("text", "答1"), ("result", "答1")],
                [("prompt", "问2"), ("start", ""), ("tool_use", "a.py")],
                [("prompt", "问3")],
                [("prompt", "问4")])
    assert _states(client, s.id) == ["done", "running", "queued", "queued"]


def test_turns_多个有start的非终态块_只有轮号最大的是running(env):
    """池是 FIFO:更早的有 start 却没留终态的块是残局(重启打断),不是在跑。"""
    client, st, _fake, project, _e = env
    s = st.sessions.ensure_current(project.id, "线")
    _seed_turns(st.turn_events.recorder_for(s.id),
                [("prompt", "问1"), ("start", ""), ("tool_use", "a.py")],
                [("prompt", "问2"), ("start", ""), ("tool_use", "b.py")])
    assert _states(client, s.id) == ["done", "running"]


def test_turns_冷启动_只有prompt但刚到_算running(env):
    """CC 进程还在起、尚未写入 start:这条只有 prompt 的轮就是在跑的那一轮。"""
    client, st, _fake, project, _e = env
    s = st.sessions.ensure_current(project.id, "线")
    _seed_turns(st.turn_events.recorder_for(s.id), [("prompt", "问")])
    assert _states(client, s.id) == ["running"]


def test_turns_冷启动_多条只有prompt_轮号最小running其后queued(env):
    """冷启动期间又来一条:整个会话至多一块 running,FIFO 先到先跑。"""
    client, st, _fake, project, _e = env
    s = st.sessions.ensure_current(project.id, "线")
    _seed_turns(st.turn_events.recorder_for(s.id), [("prompt", "问1")], [("prompt", "问2")])
    assert _states(client, s.id) == ["running", "queued"]


def test_turns_冷启动超过60秒_只有prompt的算done_不到180秒仍出块(env):
    client, st, _fake, project, engine = env
    s = st.sessions.ensure_current(project.id, "线")
    _seed_turns(st.turn_events.recorder_for(s.id), [("prompt", "没人管的话")])
    _backdate(engine, "-2 minutes", "没人管的话")
    assert _states(client, s.id) == ["done"]  # 60s 外不是在跑;180s 内还不出块


def test_turns_排队中的轮排在running之后_超过60秒仍是queued(env):
    """60 秒规则只用于「没有 running 块」的冷启动;有在跑的轮时,其后的
    只有 prompt 的块是排队,等再久也是排队。"""
    client, st, _fake, project, engine = env
    s = st.sessions.ensure_current(project.id, "线")
    _seed_turns(st.turn_events.recorder_for(s.id),
                [("prompt", "长活"), ("start", ""), ("tool_use", "a.py")],
                [("prompt", "排队的话")])
    _backdate(engine, "-2 minutes", "排队的话")
    assert _states(client, s.id) == ["running", "queued"]


def test_turns_池被占住_只有prompt的轮不论多久都是等待中(env):
    """/compact 这类占着池、却不在账本里留事件的活,会让排在后面的消息只有
    prompt、又没有 running 块可依附——池忙就是它在等的证据,60 秒规则不该把它
    判成没下文。"""
    client, st, fake, project, engine = env
    s = st.sessions.ensure_current(project.id, "线")
    st.sessions.save_cc_session(s.id, "cc-busy", "t")
    fake.busy_sids.add("cc-busy")
    _seed_turns(st.turn_events.recorder_for(s.id),
                [("prompt", "等压缩的话")], [("prompt", "再排一条")])
    _backdate(engine, "-2 minutes")
    assert _states(client, s.id) == ["running", "queued"]


def test_turns_被死轮甄别补了已中断的轮是done(env):
    """有 start 没终态、停摆且池空闲:补了「已中断」回复就算终态,不装执行中。"""
    client, st, _fake, project, engine = env
    s = st.sessions.ensure_current(project.id, "线")
    _seed_turns(st.turn_events.recorder_for(s.id),
                [("prompt", "干活到一半被重启"), ("start", ""), ("tool_use", "a.py")])
    _backdate(engine, "-1 hour")
    blocks = client.get(f"/api/sessions/{s.id}/turns").json()["blocks"]
    assert "⏹" in blocks[0]["reply"] and blocks[0]["state"] == "done"


def test_turns_should_flag_interrupted_when_stale_turn_gets_placeholder_reply(env):
    """死轮被补「已中断」回复时如实标 interrupted:前端过程行据此写「已中断」而不是「已完成」。"""
    client, st, _fake, project, engine = env
    s = st.sessions.ensure_current(project.id, "线")
    _seed_turns(st.turn_events.recorder_for(s.id),
                [("prompt", "干活到一半被重启"), ("start", ""), ("tool_use", "a.py")],
                [("prompt", "正常一轮"), ("text", "答")])
    _backdate(engine, "-1 hour")
    blocks = client.get(f"/api/sessions/{s.id}/turns").json()["blocks"]
    assert [b["interrupted"] for b in blocks] == [True, False]


def test_turns_翻页取回的轮一律done(env):
    """翻页窗口里只有 prompt+start(后续事件在更新一页)的轮不是在跑。"""
    client, st, _fake, project, _e = env
    s = st.sessions.ensure_current(project.id, "线")
    _seed_turns(st.turn_events.recorder_for(s.id),
                [("prompt", "问1"), ("start", ""), ("tool_use", "a.py")],   # seq 1-3
                [("prompt", "问2"), ("start", ""), ("text", "答2"), ("result", "答2")])  # 4-7
    r1 = client.get(f"/api/sessions/{s.id}/turns", params={"limit": 4}).json()
    assert [b["prompt"] for b in r1["blocks"]] == ["问2"]  # 最新页只含轮2
    r2 = client.get(f"/api/sessions/{s.id}/turns",
                    params={"limit": 4, "before_seq": r1["oldest_seq"]}).json()
    assert [b["prompt"] for b in r2["blocks"]] == ["问1"]
    assert all(b["state"] == "done" for b in r2["blocks"])


def test_turns窗口切在跑的轮中间_取回提问_在跑与排队都不被裁(env):
    """长任务整轮消失的纠正版:窗口起点落在在跑的轮中间,取回它的
    prompt/start 完整出块;窗口里其后只有 prompt 的块就是排队消息。"""
    client, st, _fake, project, _e = env
    s = st.sessions.ensure_current(project.id, "线")
    _seed_turns(st.turn_events.recorder_for(s.id),
                [("prompt", "问1"), ("text", "答1")],                       # seq 1-2
                [("prompt", "长活"), ("start", "")]                          # seq 3-4
                + [("tool_use", f"t{i}") for i in range(5)],                # seq 5-9
                [("prompt", "排队的话")])                                   # seq 10
    r = client.get(f"/api/sessions/{s.id}/turns", params={"limit": 4}).json()
    # 窗口 = seq 7-10:长活的尾部 3 条工具 + 排队的话
    by = {b["prompt"]: b for b in r["blocks"]}
    assert set(by) == {"长活", "排队的话"}, by.keys()
    assert by["长活"]["state"] == "running" and len(by["长活"]["steps"]) == 3
    assert by["排队的话"]["state"] == "queued"
    # 游标/指纹/还有更多仍按原窗口算,不因并入的事件而变
    assert r["oldest_seq"] == 7 and r["has_more"] is True and r["fingerprint"] == 10


def test_turns窗口切在跑的轮中间_窗口之前的排队提问一并取回(env):
    """排队消息的 prompt 排在窗口起点之前(seq 小于长活的后半段)也一并回来,
    否则用户看到的就是「空列表 + 转圈」。"""
    client, st, _fake, project, _e = env
    s = st.sessions.ensure_current(project.id, "线")
    # 三条消息各用自己的 recorder(各自绑定轮号):长活先开跑,其后两条排队
    long_rec, q1, q2 = (st.turn_events.recorder_for(s.id) for _ in range(3))
    _seed_turns(long_rec, [("prompt", "长活"), ("start", "")])          # seq 1-2
    _seed_turns(q1, [("prompt", "排队甲")])                            # seq 3
    _seed_turns(q2, [("prompt", "排队乙")])                            # seq 4
    for i in range(5):                                                 # 仍属轮 1
        long_rec.append(kind="tool_use", tool="Bash", text=f"t{i}", payload="{}")
    long_rec.flush()                                                   # seq 5-9
    r = client.get(f"/api/sessions/{s.id}/turns", params={"limit": 4}).json()
    # 窗口 = seq 6-9(全是长活的工具事件):三块的提问都在窗口之前
    by = {b["prompt"]: b for b in r["blocks"]}
    assert set(by) == {"长活", "排队甲", "排队乙"}, by.keys()
    assert by["长活"]["state"] == "running"
    assert by["排队甲"]["state"] == "queued" and by["排队乙"]["state"] == "queued"
    assert r["oldest_seq"] == 6 and r["has_more"] is True


def test_turns窗口切半轮_有终态的照旧不出_不取回(env):
    """有 result 的半轮:提问在更早一页,翻页会带回来,出了就是重复气泡。"""
    client, st, _fake, project, _e = env
    s = st.sessions.ensure_current(project.id, "线")
    _seed_turns(st.turn_events.recorder_for(s.id),
                [("prompt", "问1"), ("start", ""), ("tool_use", "a.py"), ("result", "答1")],
                [("prompt", "问2"), ("start", ""), ("text", "答2"), ("result", "答2")])
    r = client.get(f"/api/sessions/{s.id}/turns", params={"limit": 2}).json()
    assert r["blocks"] == [] and r["oldest_seq"] == 7 and r["has_more"] is True


def test_turns窗口起点是rewind留痕_不出块不取回(env):
    """起点落在只剩回滚留痕的轮上:它没有 prompt 也没有终态,但不是在跑——
    留痕之前的事件已被 trim_from 删光,取回为空,整轮照旧不出块。"""
    client, st, _fake, project, _e = env
    s = st.sessions.ensure_current(project.id, "线")
    _seed_turns(st.turn_events.recorder_for(s.id),
                [("prompt", "问1"), ("start", ""), ("tool_use", "a.py")],   # seq 1-3
                [("rewind", "已回滚到第 2 条消息之前")],                      # seq 4
                [("prompt", "问3"), ("text", "答3")])                        # seq 5-6
    r = client.get(f"/api/sessions/{s.id}/turns", params={"limit": 3}).json()
    assert [b["prompt"] for b in r["blocks"]] == ["问3"]
    assert r["oldest_seq"] == 4 and r["fingerprint"] == 6


def test_后台轮取消_中断标记同时落error_轮立刻算终态(env):
    """只落 text 时这一轮永远不是终态(要等 180 秒死轮甄别);补一条同文本
    的 error,界面立刻看到结局且不再转圈。text 留痕照旧(前端兼容)。"""
    client, st, fake, project, _engine = env
    fake.error = asyncio.CancelledError()
    client.post("/api/chat", json={"project_id": project.id, "text": "将被中断"})
    _drain(st)
    cur = st.sessions.current_of(project.id)
    kinds = [(e.kind, e.text) for e in st.turn_events.events_of(cur.id)]
    assert ("text", "⏹ 发送方中断,本轮已取消") in kinds
    assert ("error", "⏹ 发送方中断,本轮已取消") in kinds, kinds
    b = client.get(f"/api/sessions/{cur.id}/turns").json()["blocks"][0]
    assert b["reply"] == "⏹ 发送方中断,本轮已取消" and b["state"] == "done"


# ---------------------------------------------------------------- P1 真插队
def test_turns已并入标注_merged_into(env):
    """P1 S4 服务端:块 A 的 absorbed_uuids 覆盖块 B 的 prompt msg_uuid 时,
    B 标 merged_into=A 的轮号——被并入的轮有 start 无 result,不标会被误判
    执行中;state 强制 done(已终局),前端据此渲染「已并入第 N 轮」。"""
    client, st, _fake, project, _e = env
    s = st.sessions.ensure_current(project.id, "线")
    rec = st.turn_events.recorder_for(s.id)
    rec.begin()
    rec.append(kind="prompt", text="问一", msg_uuid="u1")
    rec.append(kind="start")
    rec.append(kind="result", text="答一", payload="{}",
               absorbed_uuids='["u1"]')
    rec.begin()
    rec.append(kind="prompt", text="问二(插队)", msg_uuid="u2")
    rec.append(kind="start")  # 直写即 start;result 挂在吸收它的轮
    rec.begin()
    rec.append(kind="prompt", text="问三", msg_uuid="u3")
    rec.append(kind="start")
    rec.append(kind="result", text="答二答三一并", payload="{}",
               absorbed_uuids='["u3", "u2"]')
    rec.flush()
    blocks = {b["turn_no"]: b for b in client.get(f"/api/sessions/{s.id}/turns").json()["blocks"]}
    assert blocks[2]["merged_into"] == 3, "问二被第 3 轮吸收"
    assert blocks[2]["state"] == "done", "已并入的轮是终局,不再转圈"
    assert blocks[1]["merged_into"] is None and blocks[3]["merged_into"] is None


def test_turns透出queue_paused(env):
    """P1 S2:闸门状态随 /turns 透出(前端画黄条);未暂停/无池会话恒 False。"""
    client, st, fake, project, _e = env
    s = st.sessions.ensure_current(project.id, "线")
    st.sessions.save_cc_session(s.id, "cc-p1")
    rec = st.turn_events.recorder_for(s.id)
    _seed_turns(rec, [("prompt", "问"), ("start", ""), ("text", "答")])

    r = client.get(f"/api/sessions/{s.id}/turns").json()
    assert r["queue_paused"] is False  # fake 无 queue_paused 属性:防御回 False

    fake.queue_paused = lambda cc: True
    r = client.get(f"/api/sessions/{s.id}/turns").json()
    assert r["queue_paused"] is True


def test_queue_resume端点_恢复并落账(env):
    """P1 S2:resume 端点调 runner 恢复闸门,落一笔 queue_resumed 到最近一轮;
    queue_paused/queue_resumed 不进步骤条(状态标记,不是过程事件)。"""
    client, st, fake, project, _e = env
    s = st.sessions.ensure_current(project.id, "线")
    st.sessions.save_cc_session(s.id, "cc-p1")
    rec = st.turn_events.recorder_for(s.id)
    _seed_turns(rec, [("prompt", "问"), ("start", ""), ("result", "答")])

    # 404:会话不存在
    assert client.post("/api/sessions/9999/queue/resume").status_code == 404
    # 409:会话在但闸门没开(runner 侧无暂停)
    r = client.post(f"/api/sessions/{s.id}/queue/resume")
    assert r.status_code == 409

    calls: list[str] = []

    async def _resume(cc: str) -> bool:
        calls.append(cc)
        return True

    fake.resume_queue = _resume
    r = client.post(f"/api/sessions/{s.id}/queue/resume")
    assert r.status_code == 200 and r.json()["ok"] is True
    assert calls == ["cc-p1"]
    kinds = [(e.kind, e.text) for e in st.turn_events.events_of(s.id)]
    assert ("queue_resumed", "恢复") in kinds, kinds
    # 步骤条不出现状态标记行
    blocks = client.get(f"/api/sessions/{s.id}/turns").json()["blocks"]
    assert all(stp["kind"] not in ("queue_paused", "queue_resumed")
               for b in blocks for stp in b["steps"])


# ---- 每轮更改:单文件 diff 按需拉取 ----
def _diff(client, sid: int, path: str) -> dict:
    turn_no = client.get(f"/api/sessions/{sid}/turns").json()["blocks"][0]["turn_no"]
    r = client.get(f"/api/sessions/{sid}/turns/{turn_no}/diff", params={"path": path})
    assert r.status_code == 200, r.text
    return r.json()


def test_turn_diff_should_join_patch_hunks_for_path(env):
    """同一文件多次改动按调用顺序拼接分块;别的文件的补丁不混入。"""
    client, st, _fake, project, _e = env
    s = st.sessions.ensure_current(project.id, "线")
    _seed_raw(st.turn_events.recorder_for(s.id),
              _use("toolu_A", "Edit", file_path="/w/a.py", old_string="x", new_string="y"),
              _result("toolu_A"), _patch("toolu_A", "/w/a.py", 2, 1),
              _use("toolu_C", "Edit", file_path="/w/other.py", old_string="x", new_string="y"),
              _result("toolu_C"), _patch("toolu_C", "/w/other.py", 1, 0),
              _use("toolu_B", "Edit", file_path="/w/a.py", old_string="p", new_string="q"),
              _result("toolu_B"), _patch("toolu_B", "/w/a.py", 1, 0))
    d = _diff(client, s.id, "/w/a.py")
    assert (d["path"], d["partial"]) == ("/w/a.py", False)
    assert [h["lines"] for h in d["hunks"]] == [["-x", "+y", "+y"], ["+y"]]


def test_turn_diff_should_fallback_to_unified_diff_when_edit_has_no_patch(env):
    """历史调用没存补丁:按新旧片段生成分块,行号未知记 0,标部分。"""
    client, st, _fake, project, _e = env
    s = st.sessions.ensure_current(project.id, "线")
    _seed_raw(st.turn_events.recorder_for(s.id),
              _use("toolu_A", "Edit", file_path="/w/a.py", old_string="a\nb", new_string="a\nB"),
              _result("toolu_A"))
    d = _diff(client, s.id, "/w/a.py")
    assert d["partial"] is True and len(d["hunks"]) == 1
    hunk = d["hunks"][0]
    assert hunk["old_start"] == 0
    assert "-b" in hunk["lines"] and "+B" in hunk["lines"]


def test_turn_diff_should_return_empty_partial_when_path_untouched(env):
    client, st, _fake, project, _e = env
    s = st.sessions.ensure_current(project.id, "线")
    _seed_raw(st.turn_events.recorder_for(s.id),
              _use("toolu_A", "Edit", file_path="/w/a.py", old_string="x", new_string="y"),
              _result("toolu_A"))
    assert _diff(client, s.id, "/w/none.py") == {"path": "/w/none.py", "hunks": [], "partial": True}
