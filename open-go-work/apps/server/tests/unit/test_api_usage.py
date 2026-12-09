"""usage API 用例:全局各项目聚合(pN 映射项目名)+ 会话上下文占用。

scan/usage_overview 挂 app.state(组装根注入),路由只见可调用 + domain 形状。
2026-12-09 聚合下推后 fixture 写真实转录文件、挂真 lambda:/api/usage 的
用例同时覆盖「SQL 聚合 → 路由拼装」全链路。
"""
from __future__ import annotations

import json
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


def write_transcripts(root: Path, records: list[UsageRecord]) -> None:
    """把用量记录落成转录文件(x-work-pN/<会话>.jsonl),供索引同步。"""
    for r in records:
        d = root / f"x-work-{r.project_key}"
        d.mkdir(parents=True, exist_ok=True)
        line = json.dumps({
            "type": "assistant",
            "message": {"id": r.req_id, "model": r.model, "usage": {
                "input_tokens": r.input_tokens, "output_tokens": r.output_tokens,
                "cache_read_input_tokens": r.cache_read,
                "cache_creation_input_tokens": r.cache_creation}},
            "timestamp": r.ts,
        }, ensure_ascii=False)
        (d / f"{r.session_id}.jsonl").open("a", encoding="utf-8").write(line + "\n")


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
    # 真实路径:转录文件 → 增量索引 → scan_usage(records)/usage_overview(SQL 聚合)
    from infrastructure.usage import open_usage_index, scan_usage, usage_overview

    write_transcripts(tmp_path / "projects", records)
    index = open_usage_index(tmp_path / "idx.db")
    proot = tmp_path / "projects"
    app.state.scan_usage = lambda: scan_usage(proot, index)
    app.state.usage_overview = lambda end: usage_overview(proot, index, end=end)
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


# ---------------- token 质量端点(2026-12-06 图表丰富化) ----------------
# 欠账补测:此前 /api/usage/quality 没有任何 API 层用例——domain 改了
# 契约(_pct 无样本返回 None)schema 还是 int,测试全绿但生产会 500
# (pydantic 拒 None → ResponseValidationError;mypy 对 **dict 解包看不穿)。

class FakeTurnEvents:
    """turn_event store 替身:直接吐预置的 QualityTurn 样本。"""

    def __init__(self, turns):
        self._turns = turns

    def quality_turns(self, days: int = 30, tz: int = 8):
        return self._turns


def _quality_app(turns, records=None):
    import tempfile

    from infrastructure.db import make_engine
    from infrastructure.repositories import SqliteModelStore, SqliteProjectStore

    tmp = Path(tempfile.mkdtemp())
    engine = make_engine(f"sqlite:///{tmp}/t.db")
    app = FastAPI()
    app.include_router(router)
    app.state.settings = Settings(_env_file=None, admin_key="k")
    app.state.models = SqliteModelStore(engine)
    app.state.projects = SqliteProjectStore(engine, work_root=tmp / "work")
    app.state.sessions = None
    app.state.turn_events = FakeTurnEvents(turns)
    recs = records if records is not None else []
    app.state.scan_usage = lambda: list(recs)
    return TestClient(app, headers={"x-admin-key": "k"})


def test_质量端点_三指标各带P50P95P99均值_逐模型同构():
    from domain.usage import QualityTurn

    def t(model, ttft, queue=100, gen=1000):
        return QualityTurn(ts="2026-12-06", model=model, queue_ms=queue,
                           ttft_ms=ttft, gen_ms=gen, output_tokens=100)

    turns = [t("a", 1000 * i) for i in range(1, 21)] + [t("b", 5000, queue=5, gen=300)]
    client = _quality_app(turns)
    r = client.get("/api/usage/quality")
    assert r.status_code == 200
    o = r.json()["overall"]
    assert o["samples"] == 21
    for name in ("ttft", "queue", "gen"):
        for stat in ("p50", "p95", "p99", "avg"):
            assert isinstance(o[f"{name}_{stat}_ms"], int), f"{name}_{stat}_ms"
    b = r.json()["models"]["b"]
    # 单样本模型:四个统计量都等于那个样本
    assert b["ttft_p50_ms"] == b["ttft_p95_ms"] == b["ttft_p99_ms"] == b["ttft_avg_ms"] == 5000
    assert b["gen_p99_ms"] == 300


def test_质量端点_缺数据的统计量输出null不500():
    """生产实况:glm-5.3 的 59 轮全无 start 事件 → 排队值全缺。

    旧实现在这里 500(QualityStat.queue_p50_ms: int 收到 None)。必须如实
    输出 null,前端显示「—」。
    """
    from domain.usage import QualityTurn

    turns = [
        QualityTurn(ts="2026-12-06", model="no-start", queue_ms=None,
                    ttft_ms=1500, gen_ms=9000, output_tokens=50),
        QualityTurn(ts="2026-12-06", model="no-start", queue_ms=None,
                    ttft_ms=2500, gen_ms=11000, output_tokens=60),
    ]
    client = _quality_app(turns)
    r = client.get("/api/usage/quality")
    assert r.status_code == 200, r.text
    body = r.json()
    m = body["models"]["no-start"]
    assert m["queue_p50_ms"] is None and m["queue_p99_ms"] is None and m["queue_avg_ms"] is None
    assert m["ttft_p50_ms"] == 1500  # 同一轮里有值的指标照常算
    # 直方图:queue 维度没样本 → 不炸,分位 null
    assert body["hist_ttft"]["p50_ms"] == 1500
    assert body["hist_ttft_by_model"]["no-start"]["samples"] == 2


def test_质量端点_直方图桶结构_长尾独立成桶_分位落桶():
    from domain.usage import QualityTurn

    turns = [QualityTurn(ts="2026-12-06", model="m", ttft_ms=15_000, gen_ms=1000,
                         output_tokens=10) for _ in range(5)]
    turns += [QualityTurn(ts="2026-12-06", model="m", ttft_ms=1_401_000, gen_ms=1000,
                          output_tokens=10) for _ in range(2)]
    client = _quality_app(turns)
    h = client.get("/api/usage/quality").json()["hist_ttft"]
    labels = [b["label"] for b in h["buckets"]]
    assert labels[-1] == "≥30m" and len(labels) == 11
    by = {b["label"]: b["count"] for b in h["buckets"]}
    assert by["10-30s"] == 5 and by["10-30m"] == 2  # P99 长尾独立成桶,不糊末桶
    assert h["p50_ms"] == 15_000 and h["p99_ms"] == 1_401_000


def test_质量端点_构成饼图_供应商标签来自模型目录_未知落其他():
    client = _quality_app([], records=[
        rec("s", "p1", "glm-5.3", "2026-12-06T00:00:00Z", 100, 10),
        rec("s", "p1", "mystery", "2026-12-06T00:00:01Z", 5, 5),
    ])
    from domain.model_router import ModelEntry

    store = client.app.state.models
    store.create(ModelEntry(alias="glm-5.3", litellm_model="anthropic/glm-5.3",
                            base_url="https://open.bigmodel.cn/api/anthropic"))
    bd = client.get("/api/usage/quality").json()["breakdown"]
    assert [s["name"] for s in bd["by_vendor"]] == ["智谱", "其他"]
    assert bd["by_model"][0]["vendor"] == "智谱"
    assert bd["by_model"][1]["vendor"] == "其他"  # 目录里没有的别名
    # 四维扇区:只看名字与值(零值的缓存读/缓存写不出)
    assert [(s["name"], s["value"]) for s in bd["by_dim"]] == [("输入", 105), ("输出", 15)]


def test_质量端点_零样本不炸():
    client = _quality_app([])
    r = client.get("/api/usage/quality")
    assert r.status_code == 200
    body = r.json()
    assert body["overall"]["samples"] == 0
    assert body["overall"]["ttft_p50_ms"] is None
    assert body["breakdown"] == {"by_vendor": [], "by_model": [], "by_dim": []}
