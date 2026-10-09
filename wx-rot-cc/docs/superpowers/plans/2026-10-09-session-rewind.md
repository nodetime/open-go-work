# 会话回滚(rewind)实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 微信/网页双端可把会话回滚到某条人类消息之前——截断 CC 转录 + 收池进程 + 清事件,CC 真失忆、token 真回收。

**Architecture:** 转录 jsonl 是 CC 唯一长期记忆,server 是唯一写入方。四步时序:校验(busy/轮号有效)→ close_session 停笔 → 截断三件事(备份→重写→删事件+分隔事件)→ 下条消息 --resume 自然接上。四入口(/rewind、/rewind N、API、消息长按/右键)汇到同一服务函数。

**Tech Stack:** FastAPI + SQLAlchemy(现有)、纯文件操作 jsonl、React 既有浮层模式。

**Spec:** `apps/server/data/work/p1/tmp/rewind-design.html`(设计图,已获用户批准)

## Global Constraints

- 后端代码在 `apps/server/src/`,测试 `apps/server/tests/unit/`(pytest,中文测试名,TestClient + 真文件不 mock 磁盘)
- 前端在 `apps/web/src/`,构建 `npm run build`(tsc 必须零错)
- 所有 commit 中文 message,结尾 `Co-Authored-By: Claude Code <noreply@anthropic.com>`
- 「回滚到第 N 条人类消息之前」:第 N 条 user 行**及其后**全部移除
- 真·人类消息判定:jsonl 行 `type=="user"` 且 `message.content` 为 **str**(list = 工具结果)且 `isSidechain` 非 true
- 部署纪律:后端改动 commit 后 `systemctl --user restart wx-rot-cc`,确认 journal 里 `Application startup complete` 才算部署

---

### Task 1: 转录定位与截断(纯函数)

**Files:**
- Create: `apps/server/src/infrastructure/transcript.py`
- Test: `apps/server/tests/unit/test_transcript.py`

**Interfaces:**
- Produces:
  - `transcript_path(cwd: Path, sid: str) -> Path` — `~/.claude/projects/<cwd 转义>/<sid>.jsonl`;转义规则:`str(cwd.resolve()).replace("/", "-")`
  - `count_user_turns(p: Path) -> int` — 真·人类消息行数
  - `truncate_before_nth_user(p: Path, n: int) -> int` — 截到第 n 个 user 行之前,返回保留行数;先备份 `p.with_suffix(f".rewind-{ts}.bak")`,同前缀 bak 只留 3 份最新的

- [ ] **Step 1: 写失败测试**

```python
"""转录截断:定位/计数/备份/重写——rewind 的核心纯函数。"""
import json
from pathlib import Path

from infrastructure.transcript import (
    count_user_turns, transcript_path, truncate_before_nth_user,
)


def _line(d: dict) -> str:
    return json.dumps(d, ensure_ascii=False)


def _mk(path: Path) -> None:
    path.parent.mkdir(parents=True)
    lines = [
        {"type": "user", "message": {"content": "第一条"}},
        {"type": "assistant", "message": {"content": "回复1"}},
        {"type": "user", "message": {"content": [{"type": "tool_result"}]}},  # 工具结果,不算
        {"type": "assistant", "message": {"content": [{"type": "tool_use"}]}},
        {"type": "user", "isSidechain": True, "message": {"content": "侧链"}},  # 侧链,不算
        {"type": "user", "message": {"content": "第二条"}},
        {"type": "assistant", "message": {"content": "回复2"}},
        {"type": "user", "message": {"content": "第三条"}},
        {"type": "assistant", "message": {"content": "回复3"}},
    ]
    path.write_text("\n".join(_line(d) for d in lines) + "\n", encoding="utf-8")


def test_计数只认真人类消息(tmp_path):
    f = tmp_path / "t.jsonl"
    _mk(f)
    assert count_user_turns(f) == 3


def test_截断到第二条之前_备份存在(tmp_path):
    f = tmp_path / "t.jsonl"
    _mk(f)
    kept = truncate_before_nth_user(f, 2)
    rows = [json.loads(l) for l in f.read_text(encoding="utf-8").splitlines()]
    assert kept == len(rows) == 2  # 第一条+回复1
    assert rows[0]["message"]["content"] == "第一条"
    baks = list(tmp_path.glob("t.rewind-*.bak"))
    assert len(baks) == 1
    bak_rows = [json.loads(l) for l in baks[0].read_text(encoding="utf-8").splitlines()]
    assert bak_rows[5]["message"]["content"] == "第二条"  # 备份是原文件


def test_转录路径转义(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    from infrastructure import transcript as tm
    p = transcript_path(Path("/home/admin/x/work/p1"), "sid-1")
    assert p == tmp_path / ".claude/projects/-home-admin-x-work-p1/sid-1.jsonl"
```

- [ ] **Step 2: 跑测试确认失败**

Run: `cd apps/server && python3 -m pytest tests/unit/test_transcript.py -q`
Expected: FAIL(ModuleNotFoundError / ImportError)

- [ ] **Step 3: 最小实现**

```python
"""CC 转录定位与截断:rewind 的文件面(纯函数,不碰池/DB)。"""
import json
import time
from pathlib import Path


def transcript_path(cwd: Path, sid: str) -> Path:
    home = Path.home()
    key = str(Path(cwd).resolve()).replace("/", "-")
    return home / ".claude/projects" / key / f"{sid}.jsonl"


def _is_human(d: dict) -> bool:
    return (
        d.get("type") == "user"
        and isinstance(d.get("message", {}).get("content"), str)
        and not d.get("isSidechain")
    )


def count_user_turns(p: Path) -> int:
    n = 0
    for line in p.read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            n += _is_human(d)
    return n


def truncate_before_nth_user(p: Path, n: int) -> int:
    lines = p.read_text(encoding="utf-8").splitlines()
    bak = p.with_name(f"{p.stem}.rewind-{int(time.time())}.bak")
    bak.write_text("\n".join(lines) + "\n", encoding="utf-8")
    old = sorted(p.parent.glob(f"{p.stem}.rewind-*.bak"))
    for b in old[:-3]:
        b.unlink(missing_ok=True)
    seen, keep = 0, []
    for line in lines:
        if line.strip():
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                d = {}
            if _is_human(d):
                seen += 1
                if seen == n:
                    break
        keep.append(line)
    p.write_text("\n".join(keep) + "\n", encoding="utf-8")
    return len(keep)
```

- [ ] **Step 4: 跑测试确认通过**

Run: `cd apps/server && python3 -m pytest tests/unit/test_transcript.py -q`
Expected: 3 passed

- [ ] **Step 5: Commit**

```bash
git add apps/server/src/infrastructure/transcript.py apps/server/tests/unit/test_transcript.py
git commit -m "feat: 转录定位与截断纯函数——rewind 的文件面"
```

---

### Task 2: TurnEventStore 补 trim_from / max_turn_no

**Files:**
- Modify: `apps/server/src/infrastructure/repositories.py`(SqliteTurnEventStore 类,begin_turn 在 913 行附近)
- Test: 已有事件测试文件或新建 `apps/server/tests/unit/test_turn_store_trim.py`

**Interfaces:**
- Consumes: 现有 `SqliteTurnEventStore(engine)`、`append(session_id, turn_no, *, kind, ...)`
- Produces:
  - `trim_from(session_id: int, turn_no: int) -> int` — DELETE turn_no >= N,返回删除行数
  - `max_turn_no(session_id: int) -> int` — 最大轮号(无事件 0)

- [ ] **Step 1: 写失败测试**

```python
"""turn_event 的轮次裁剪:rewind 的视图面。"""
import sqlalchemy as sa

from infrastructure.db import make_engine
from infrastructure.repositories import SqliteTurnEventStore


def _store(tmp_path):
    engine = make_engine(f"sqlite:///{tmp_path}/t.db")
    st = SqliteTurnEventStore(engine)
    for t in (1, 1, 2, 2, 3):
        st.append(9, t, kind="text", text="x")
    return st


def test_trim_from删到指定轮之前(tmp_path):
    st = _store(tmp_path)
    assert st.max_turn_no(9) == 3
    assert st.trim_from(9, 2) == 3  # 轮2×2 + 轮3×1? 轮3 只有1条 → 2+1=3? 实际 2,2,3 共3条
    assert st.max_turn_no(9) == 1


def test_trim_from无匹配返回0(tmp_path):
    st = _store(tmp_path)
    assert st.trim_from(9, 99) == 0
```

- [ ] **Step 2: 确认失败**

Run: `cd apps/server && python3 -m pytest tests/unit/test_turn_store_trim.py -q`
Expected: FAIL(AttributeError: trim_from)

- [ ] **Step 3: 实现(加进 SqliteTurnEventStore)**

```python
    def trim_from(self, session_id: int, turn_no: int) -> int:
        """删 turn_no >= N 的事件(rewind 截视图);返回删除行数。"""
        with Session(self._engine) as s:
            n = s.execute(
                sa_delete(TurnEventRow).where(
                    TurnEventRow.session_id == session_id,
                    TurnEventRow.turn_no >= turn_no,
                )
            ).rowcount
            s.commit()
            return n or 0

    def max_turn_no(self, session_id: int) -> int:
        with Session(self._engine) as s:
            cur = s.scalars(
                select(TurnEventRow.turn_no)
                .where(TurnEventRow.session_id == session_id)
                .order_by(TurnEventRow.turn_no.desc())
                .limit(1)
            ).first()
            return cur or 0
```

(`from sqlalchemy import delete as sa_delete` 按文件现有 import 风格并入)

- [ ] **Step 4: 确认通过 + 全量回归**

Run: `cd apps/server && python3 -m pytest tests/unit/test_turn_store_trim.py -q && python3 -m pytest -q`
Expected: 全绿

- [ ] **Step 5: Commit**

```bash
git add apps/server/src/infrastructure/repositories.py apps/server/tests/unit/test_turn_store_trim.py
git commit -m "feat: turn_event 轮次裁剪——rewind 的视图面"
```

---

### Task 3: rewind 服务(四步时序)

**Files:**
- Create: `apps/server/src/application/rewind_service.py`
- Test: `apps/server/tests/unit/test_rewind_service.py`

**Interfaces:**
- Consumes: Task1 `transcript_path/count_user_turns/truncate_before_nth_user`;Task2 `trim_from/max_turn_no`;现有 `runner.close_session(sid)`、`runner.is_busy(sid)`(claude_runner.py:510-522)
- Produces:
  - `class RewindError(Exception)` — msg 面向用户
  - `async def rewind_session(runner, turn_events, cwd: Path, cc_session_id: str, db_session_id: int, n: int) -> str` — 成功返回回执文案;抛 RewindError(busy/转录缺失/轮号越界)

- [ ] **Step 1: 写失败测试**

```python
"""rewind 服务:四步时序的编排(busy 拒/停笔/截三件)。"""
import asyncio
import json
from pathlib import Path

import pytest

from application.rewind_service import RewindError, rewind_session
from infrastructure.transcript import count_user_turns


class FakeRunner:
    def __init__(self):
        self.busy, self.closed = False, []

    def is_busy(self, sid): return self.busy

    async def close_session(self, sid): self.closed.append(sid)


class FakeStore:
    def __init__(self, max_turn): self._max = max_turn

    def max_turn_no(self, sid): return self._max

    def trim_from(self, sid, n): self.trimmed = n; return 2

    def append(self, sid, turn_no, *, kind, **kw): self.mark = (turn_no, kind)


def _mk_transcript(tmp_path, sid, users=3):
    lines = []
    for i in range(users):
        lines.append({"type": "user", "message": {"content": f"m{i+1}"}})
        lines.append({"type": "assistant", "message": {"content": f"r{i+1}"}})
    p = tmp_path / f"{sid}.jsonl"
    p.write_text("\n".join(json.dumps(l, ensure_ascii=False) for l in lines) + "\n",
                 encoding="utf-8")
    return p


def test_回滚成功_四步齐发(tmp_path):
    sid = "s-1"
    _mk_transcript(tmp_path, sid)
    r, st = FakeRunner(), FakeStore(max_turn=3)
    msg = asyncio.run(rewind_session(r, st, tmp_path, sid, 7, 2))
    assert r.closed == [sid]              # 停笔
    assert st.trimmed == 2                # 事件裁剪
    assert st.mark == (2, "rewind")       # 分隔事件
    assert count_user_turns(tmp_path / f"{sid}.jsonl") == 1  # 转录剩第1条
    assert "2" in msg


def test_busy拒绝(tmp_path):
    sid = "s-2"
    _mk_transcript(tmp_path, sid)
    r, st = FakeRunner(), FakeStore(max_turn=3)
    r.busy = True
    with pytest.raises(RewindError, match="任务"):
        asyncio.run(rewind_session(r, st, tmp_path, sid, 7, 1))


def test_轮号越界拒绝(tmp_path):
    sid = "s-3"
    _mk_transcript(tmp_path, sid)
    r, st = FakeRunner(), FakeStore(max_turn=3)
    with pytest.raises(RewindError, match="范围"):
        asyncio.run(rewind_session(r, st, tmp_path, sid, 7, 4))
```

- [ ] **Step 2: 确认失败**

Run: `cd apps/server && python3 -m pytest tests/unit/test_rewind_service.py -q`
Expected: FAIL(ModuleNotFoundError)

- [ ] **Step 3: 实现**

```python
"""rewind 服务:四步时序编排(校验→停笔→截三件)。

转录是 CC 唯一长期记忆,截它=真失忆;先 close_session 再动文件,
追加与重写绝不并发。"""
import contextlib
from pathlib import Path

from infrastructure.transcript import (
    count_user_turns, transcript_path, truncate_before_nth_user,
)


class RewindError(Exception):
    """面向用户的回滚失败原因。"""


async def rewind_session(runner, turn_events, cwd: Path, cc_session_id: str,
                         db_session_id: int, n: int) -> str:
    if runner.is_busy(cc_session_id):
        raise RewindError("任务进行中,等它完成再回滚")
    p = transcript_path(cwd, cc_session_id)
    if not p.exists():
        raise RewindError(f"转录不存在:{cc_session_id[:8]}")
    total = count_user_turns(p)
    if not 1 <= n <= total:
        raise RewindError(f"轮号需在 1~{total} 范围")
    await runner.close_session(cc_session_id)  # 先停笔
    try:
        truncate_before_nth_user(p, n)
    except OSError as e:  # 截断失败即整体失败(备份已在 .bak)
        raise RewindError(f"转录截断失败:{e}") from e
    removed = turn_events.trim_from(db_session_id, n)
    with contextlib.suppress(Exception):
        turn_events.append(db_session_id, n, kind="rewind",
                            text=f"已回滚到第 {n} 条消息之前")
    return f"已回滚:移除第 {n} 条人类消息起的 {removed} 条事件记录,下条消息冷启动接上"
```

- [ ] **Step 4: 确认通过**

Run: `cd apps/server && python3 -m pytest tests/unit/test_rewind_service.py -q`
Expected: 3 passed

- [ ] **Step 5: Commit**

```bash
git add apps/server/src/application/rewind_service.py apps/server/tests/unit/test_rewind_service.py
git commit -m "feat: rewind 服务——四步时序编排"
```

---

### Task 4: API 路由

**Files:**
- Modify: `apps/server/src/api/schemas.py`(加 RewindIn)
- Modify: `apps/server/src/api/routes.py`(sessions 路由段)
- Test: `apps/server/tests/unit/test_api_sessions.py`(沿用 env fixture)

**Interfaces:**
- Consumes: Task3 `rewind_session/RewindError`;现有 `request.app.state.claude`(runner)、`request.app.state.turn_events`、session 查取(该文件已有按 id 取 session 的模式,照抄)
- Produces: `POST /api/sessions/{session_id}/rewind`,body `{"turn_no": int}` → 200 `{"ok": true, "message": str}` / 404 / 409(失败原因进 detail)

- [ ] **Step 1: 写失败测试(追加到 test_api_sessions.py)**

```python
def test_rewind端点_回滚成功(env, tmp_path, monkeypatch):
    client, st, fake, project, _ = env
    import json as _j
    # 造转录:cwd 对应 key 目录下 sid.jsonl
    from infrastructure.transcript import transcript_path
    sess = st.create(project.id, "回滚线")
    sid = "rewind-sid-01"
    st.bind_cc(sess.id, sid)  # 若无此方法,按该文件会话绑定惯例调整
    p = transcript_path(Path(project.cwd), sid)
    p.parent.mkdir(parents=True, exist_ok=True)
    lines = []
    for i in range(2):
        lines.append({"type": "user", "message": {"content": f"m{i}"}})
        lines.append({"type": "assistant", "message": {"content": f"r{i}"}})
    p.write_text("\n".join(_j.dumps(x, ensure_ascii=False) for x in lines) + "\n",
                 encoding="utf-8")
    r = client.post(f"/api/sessions/{sess.id}/rewind", json={"turn_no": 2})
    assert r.status_code == 200 and "已回滚" in r.json()["message"]


def test_rewind端点_轮号越界409(env):
    client, st, fake, project, _ = env
    sess = st.create(project.id, "回滚线2")
    r = client.post(f"/api/sessions/{sess.id}/rewind", json={"turn_no": 1})
    assert r.status_code in (404, 409)  # 无转录即 409/404,不 500
```

(测试里 session↔cc_session_id 的绑定调用按 SqliteSessionStore 实际方法名微调,以 `grep -n "cc_session_id" apps/server/src/infrastructure/repositories.py` 为准)

- [ ] **Step 2: 确认失败** — `pytest tests/unit/test_api_sessions.py -k rewind -q` → FAIL(404 路由不存在)

- [ ] **Step 3: 实现**

schemas.py:
```python
class RewindIn(BaseModel):
    turn_no: int  # 回滚到第 N 条人类消息之前
```

routes.py(紧挨现有 session 路由;导入 RewindIn 与 rewind_session/RewindError):
```python
@router.post("/api/sessions/{session_id}/rewind")
async def session_rewind(request: Request, session_id: int, body: RewindIn) -> dict:
    """回滚到第 N 条人类消息之前:截转录+收池+裁事件(设计见 tmp/rewind-design.html)。"""
    _admin(request)
    sess = _session_of(request, session_id)  # 沿用该文件既有取会话辅助;无则内联同款查找
    if not sess.cc_session_id:
        raise HTTPException(409, "该会话尚无 CC 锚点,无可回滚")
    try:
        msg = await rewind_session(
            request.app.state.claude, request.app.state.turn_events,
            Path(_project_cwd_of(request, sess.project_id)),  # 项目 cwd,沿现有取法
            sess.cc_session_id, sess.id, body.turn_no,
        )
    except RewindError as e:
        raise HTTPException(409, str(e)) from e
    return {"ok": True, "message": msg}
```

- [ ] **Step 4: 确认通过 + 全量** — `python3 -m pytest -q` 全绿

- [ ] **Step 5: Commit** — `git commit -m "feat: POST /sessions/{id}/rewind——回滚 API"`

---

### Task 5: 微信 /rewind 指令(菜单 + 带参)

**Files:**
- Modify: `apps/server/src/application/process_message.py`(294 行附近,compact 分支同款位置)
- Test: `apps/server/tests/unit/test_api_sessions.py` 或 process 层测试

**Interfaces:**
- Consumes: Task3 `rewind_session`;现有 `parsed.slash` 分发、`pending_choices.show(sender, kind, values) / consume(sender, digits)`、`SqliteSessionStore` 最近 user 轮文本查询(无则用 turn_event kind=='prompt' 的 text,以现有事件落法为准:轮首条事件 text 即用户输入)

- Produces: `/rewind`(出数字菜单,两分钟内回数字执行)与 `/rewind 3`(直接执行);回执微信文案

- [ ] **Step 1: 写失败测试**

```python
def test_rewind指令_带参直达(env, monkeypatch):
    client, st, fake, project, _ = env
    # 造会话+转录+一轮事件(内容同 Task4 测试的搭法)
    ...
    r = client.post("/api/chat", json={"project_id": project.id, "text": "/rewind 1"})
    assert r.status_code == 200
    assert "已回滚" in r.json()["reply"]


def test_rewind指令_无参出菜单(env):
    ...
    r = client.post("/api/chat", json={"project_id": project.id, "text": "/rewind"})
    assert "回复数字" in r.json()["reply"] and fake.calls == []
```

- [ ] **Step 2: 确认失败** — FAIL(指令未注册,走 CC 正文或 422)

- [ ] **Step 3: 实现(process_message.py 分支)**

```python
        elif parsed.slash == "rewind":
            # 回滚:带参直达,无参出数字菜单(pending-choice 两分钟内有效)
            reply = await handle_rewind(sender, body.text, session, project)
            ...  # 按该文件指令分支的回执返回惯例
```

`handle_rewind`(同文件或 rewind_service 内):带参调 rewind_session;无参取最近 ≤5 条 user 轮文本(`turn_events` 查 kind 为用户输入的事件),`pending.show(sender, "rewind", texts)` 后回「最近的 N 条消息:1. xxx…回复数字回滚到该条之前」;`consume` 命中的数字(从大到小映射轮号)再走 rewind_session。

- [ ] **Step 4: 确认通过 + 全量**

- [ ] **Step 5: Commit** — `git commit -m "feat: /rewind 指令——菜单式与带参回滚"`

---

### Task 6: 前端——长按/右键菜单 + 确认 + API 客户端

**Files:**
- Modify: `apps/web/src/lib/sessionsApi.ts`(加 rewindSession)
- Modify: `apps/web/src/pages/ChatPage.tsx`(TurnView 用户气泡,1561 行 `if (user)` 分支)

**Interfaces:**
- Consumes: Task4 `POST /api/sessions/{id}/rewind`;现有 `post` helper(sessionsApi)、TurnView 的 `turn.turnNo`、ChatPage 的 turns 刷新路径(重拉 fetchSessionTurns 的既有函数)
- Produces: `rewindSession(sessionId: number, turnNo: number): Promise<{message: string}>`

- [ ] **Step 1: sessionsApi.ts 追加**

```ts
/** 回滚到第 N 条人类消息之前(截转录+收池+裁事件)。 */
export function rewindSession(
  sessionId: number,
  turnNo: number
): Promise<{ ok: boolean; message: string }> {
  return postJson(`api/sessions/${sessionId}/rewind`, { turn_no: turnNo })
}
```

(`postJson` 若无,按该文件 getJson 同款加一个带 body 的 POST helper)

- [ ] **Step 2: TurnView 用户气泡加长按/右键**

在 1561 行 `if (user)` 的返回根元素上加:
- `onContextMenu`:preventDefault → 开菜单(桌面右键)
- 长按:pointerdown 起 500ms 计时,pointerup/pointercancel/移动>10px 取消 → 开菜单(手机)
- 菜单浮层:绝对定位小卡两项「⟲ 回滚到此刻」「复制文本」,点外关闭(复用模型菜单的 mousedown-close 模式,ChatPage 1186 行附近已有)
- 点「⟲ 回滚到此刻」→ `window.confirm`(与 git discard 同款强确认):「回滚到这条消息之前?之后的对话将移除,CC 将失忆(有备份)。」→ 确认后 `rewindSession(sessionId, turn.turnNo)` → 成功后调 ChatPage 传入的 `onRewound()`(props 新增,内部重拉 turns)

Turn 结构若缺 turnNo:核对 `apps/web/src/lib/turns.ts` 的 Turn 字段,turnsFromBlocks 未映射则补映射(后端 turns 响应已含轮号,查 `fetchSessionTurns` 响应字段)。

- [ ] **Step 3: tsc + build 零错**

Run: `cd apps/web && npx tsc --noEmit -p tsconfig.app.json && npm run build`

- [ ] **Step 4: pw 双视口验证(手机长按 = pointerdown+500ms+pointerup;桌面 contextmenu)**

脚本要点:对某条用户气泡 `page.dispatch_event("pointerdown")` → wait 600ms → `pointerup` → 断言菜单可见 → 点「⟲ 回滚到此刻」→ 处理 confirm(`page.on("dialog", accept)`)→ 断言 turns 刷新后少一轮 + ⟲ 分隔线出现。手机/桌面各一遍,截图留档。

- [ ] **Step 5: Commit** — `git commit -m "feat: 消息长按/右键回滚——⟲ 菜单+强确认"`

---

### Task 7: 部署与端到端验收

**Files:** 无新文件(操作+验证)

- [ ] **Step 1: 全量测试** — `cd apps/server && python3 -m pytest -q` + `cd apps/web && npm test`
- [ ] **Step 2: 重启部署** — `systemctl --user restart wx-rot-cc && sleep 7`,journal 确认 `Application startup complete`
- [ ] **Step 3: 真 e2e**(隔离项目,勿碰默认会话):建 `rewind-e2e` 项目 → 对话两轮(造 turn_event+转录)→ API rewind turn_no=1 → 断言:cc-link 灰(进程已收)、turns 只剩 ⟲ 分隔线、再发一条消息 CC 无损接上且回复不串台 → 清理项目
- [ ] **Step 4: Commit(若有收尾改动)与验收记录** — 在本计划勾完 checkbox,向用户汇报(附 e2e 证据)
