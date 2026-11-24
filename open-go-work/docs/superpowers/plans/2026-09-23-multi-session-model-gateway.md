# 多会话与模型网关实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 会话升为项目下一等实体（多会话/切换/微信与 Web 分线），模型配置入数据库并经内嵌 LiteLLM 网关热切换。

**Architecture:** 新增 `chat_session`（项目 1:N 会话，`project.current_session_id` 指针给微信端）与 `model_config` 两表；模型解析收敛到纯函数 `resolve_model`（vision > 会话覆盖 > 全局默认，无启用条目时回退 env 直连）；server 托管 LiteLLM proxy 子进程，`claude_runner` 在传 `--model` 时同时注入网关 env（绑定式：无模型则不注入、保持直连现状）。

**Tech Stack:** Python 3.12 + FastAPI + SQLAlchemy 2.0 + Alembic（apps/server，uv）；React + Vite（apps/web）；litellm[proxy]（可选依赖）。

**Spec:** `open-go-work/docs/superpowers/specs/2026-09-23-multi-session-and-model-gateway-design.md`

## Global Constraints

- 后端测试：`cd apps/server && uv run pytest tests/unit -x -q`；每个 Task 结束必须全绿。
- 后端质量门：`uv run ruff check src tests` + `uv run mypy src`（domain 层最严）。
- 前端验证：`cd apps/web && npm run build`（无测试框架，构建通过 + 手工验收）。
- ruff line-length 100；注释/commit 一律中文；commit 尾注 `Co-Authored-By: Claude Code <noreply@anthropic.com>`。
- 「零变化」硬约束：不配任何模型条目、不用新命令时，微信与 `/api/chat` 行为与旧版一致。
- 仓库根 `/home/admin/workspace/tech-research/open-go-work`；下文相对路径以 `apps/server/`、`apps/web/` 为根。

---

### Task 1: 模型解析纯函数（domain/model_router.py）

**Files:**
- Create: `apps/server/src/domain/model_router.py`
- Test: `apps/server/tests/unit/test_model_router.py`

**Interfaces:**
- Produces: `ModelEntry`（frozen dataclass：`alias: str, litellm_model: str, is_default: bool = False, is_vision: bool = False, enabled: bool = True, base_url: str = "", api_key: str = "", remark: str = ""`）与
  `resolve_model(entries, *, session_alias, has_attachments, env_default="", env_vision="") -> str | None`。
  Task 4/6/9/11 消费。

- [ ] **Step 1: 写失败测试** `tests/unit/test_model_router.py`

```python
"""模型解析纯函数:规则表驱动(spec §5.1)+ env 直连回退。"""
from domain.model_router import ModelEntry, resolve_model


def E(alias: str, **kw: object) -> ModelEntry:
    return ModelEntry(alias=alias, litellm_model=f"openai/{alias}", **kw)  # type: ignore[arg-type]


def test_无启用条目_回退env直连_存量零变化():
    assert resolve_model([], session_alias="x", has_attachments=False,
                         env_default="glm-5.3") == "glm-5.3"
    assert resolve_model([], session_alias=None, has_attachments=True,
                         env_vision="glm-5.3-flash") == "glm-5.3-flash"
    assert resolve_model([], session_alias=None, has_attachments=False) is None


def test_会话覆盖优先于全局默认():
    entries = [E("m-default", is_default=True), E("m-fast")]
    assert resolve_model(entries, session_alias="m-fast", has_attachments=False) == "m-fast"
    assert resolve_model(entries, session_alias=None, has_attachments=False) == "m-default"


def test_会话覆盖指向已停用或已删条目_视若无覆盖():
    entries = [E("m-off", enabled=False), E("m-default", is_default=True)]
    assert resolve_model(entries, session_alias="m-off", has_attachments=False) == "m-default"
    assert resolve_model(entries, session_alias="ghost", has_attachments=False) == "m-default"


def test_带附件且会话未选_走视觉条目():
    entries = [E("m-default", is_default=True), E("m-eye", is_vision=True)]
    assert resolve_model(entries, session_alias=None, has_attachments=True) == "m-eye"


def test_带附件且会话已选视觉模型_不再切换():
    entries = [E("m-eye", is_vision=True), E("m-eye2", is_vision=True)]
    assert resolve_model(entries, session_alias="m-eye", has_attachments=True) == "m-eye"


def test_带附件且会话选了非视觉_安全网覆盖():
    entries = [E("m-fast"), E("m-eye", is_vision=True)]
    assert resolve_model(entries, session_alias="m-fast", has_attachments=True) == "m-eye"


def test_带附件但无视觉条目_维持会话覆盖():
    entries = [E("m-fast")]
    assert resolve_model(entries, session_alias="m-fast", has_attachments=True) == "m-fast"


def test_有条目但无默认且无覆盖_返回None():
    entries = [E("m-fast")]
    assert resolve_model(entries, session_alias=None, has_attachments=False) is None
```

- [ ] **Step 2: 跑测试确认失败**

Run: `cd apps/server && uv run pytest tests/unit/test_model_router.py -q`
Expected: FAIL（ModuleNotFoundError: domain.model_router）

- [ ] **Step 3: 实现** `src/domain/model_router.py`

```python
"""领域规则:模型解析(纯函数,零 IO)。

优先级(spec §5.1):
  1) 带附件且有启用的视觉条目,且(未选会话模型 或 所选非视觉)→ 视觉条目
  2) 会话覆盖(存在且启用)
  3) 全局默认条目
无任何启用条目时沿用 env 直连(存量行为零变化)。
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ModelEntry:
    """模型目录条目:alias 即 --model 值与 litellm model_name。"""

    alias: str
    litellm_model: str
    is_default: bool = False
    is_vision: bool = False
    enabled: bool = True
    base_url: str = ""
    api_key: str = ""
    remark: str = ""


def resolve_model(
    entries: Sequence[ModelEntry],
    *,
    session_alias: str | None,
    has_attachments: bool,
    env_default: str = "",
    env_vision: str = "",
) -> str | None:
    enabled = [e for e in entries if e.enabled]
    if not enabled:  # 网关体系未启用:env 直连(存量路径)
        if has_attachments and env_vision:
            return env_vision
        return env_default or None
    vision_aliases = {e.alias for e in enabled if e.is_vision}
    default = next((e for e in enabled if e.is_default), None)
    chosen = session_alias if session_alias in {e.alias for e in enabled} else None
    if has_attachments and vision_aliases and chosen not in vision_aliases:
        return next(iter(vision_aliases))  # 附件安全网
    return chosen or (default.alias if default else None)
```

- [ ] **Step 4: 跑测试确认通过**（命令同 Step 2，Expected: 8 passed）
- [ ] **Step 5: Commit** `git add -A && git commit -m "feat: 模型解析纯函数——vision/会话覆盖/全局默认三级,env 直连兜底"`

---

### Task 2: e008 迁移（chat_session / model_config / project 指针 / 流水修复列）

**Files:**
- Create: `apps/server/migrations/versions/e008_sessions_models.py`
- Modify: `apps/server/src/infrastructure/repositories.py`（仅追加 ORM 行：`ChatSessionRow`、`ModelConfigRow`；`ProjectRow` 加列；`MessageRecordRow` 加列）
- Test: `apps/server/tests/unit/test_e008_migration.py`

**Interfaces:**
- Produces: 表 `chat_session(id PK, project_id FK, title, cc_session_id NULL, model_alias NULL, created_at, updated_at)`、
  `model_config(id PK, alias UNIQUE, litellm_model, base_url NULL, api_key NULL, is_default 0, is_vision 0, enabled 1, remark '', created_at, updated_at)`、
  `project.current_session_id NULL`、`message_record.session_id NULL`。
  数据迁移：旧 `project_session` 每行 → `chat_session` 一行（title='历史会话'）+ 指针；相对 cwd 修正为绝对；env 种子条目（**停用**，运行时无启用条目会退 env 直连，故零变化）；drop `project_session`、遗留 `conversation`/`user_pack`。

- [ ] **Step 1: ORM 行追加**（repositories.py，紧跟 `ProjectSessionRow` 位置替换；`ProjectRow` 加 `current_session_id: Mapped[int | None] = mapped_column(ForeignKey("chat_session.id"), default=None)`，放在 `created_at` 之前；`MessageRecordRow` 在 `project_id` 行后加 `session_id: Mapped[int | None] = mapped_column(default=None, index=True)`）

```python
class ChatSessionRow(Base):
    """会话(一等实体):项目下的对话线,--resume 锚点在其 cc_session_id。"""

    __tablename__ = "chat_session"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("project.id"), index=True)
    title: Mapped[str] = mapped_column(String(64), default="")
    cc_session_id: Mapped[str | None] = mapped_column(String(128), default=None)
    model_alias: Mapped[str | None] = mapped_column(String(64), default=None)
    created_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))
    updated_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))


class ModelConfigRow(Base):
    """模型目录:alias 即 --model 值;经 litellm 网关路由到任意 provider。"""

    __tablename__ = "model_config"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    alias: Mapped[str] = mapped_column(String(64), unique=True)
    litellm_model: Mapped[str] = mapped_column(String(128))
    base_url: Mapped[str | None] = mapped_column(String(256), default=None)
    api_key: Mapped[str | None] = mapped_column(String(256), default=None)
    is_default: Mapped[bool] = mapped_column(default=False)
    is_vision: Mapped[bool] = mapped_column(default=False)
    enabled: Mapped[bool] = mapped_column(default=True)
    remark: Mapped[str] = mapped_column(String(128), default="")
    created_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))
    updated_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))
```

同时**删除** `ProjectSessionRow` 类（旧表 drop）。

- [ ] **Step 2: 写迁移失败测试** `tests/unit/test_e008_migration.py`

```python
"""e008 迁移:旧 project_session 归位 chat_session、cwd 绝对化、env 种子停用。"""
import os
from pathlib import Path

import sqlalchemy as sa
from alembic import command
from alembic.config import Config

SERVER_ROOT = Path(__file__).resolve().parents[2]


def run(db: Path, rev: str) -> None:
    os.environ["OGW_DB_PATH"] = str(db)  # migrations/env.py 从 Settings 取库地址
    cfg = Config(str(SERVER_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(SERVER_ROOT / "migrations"))
    command.upgrade(cfg, rev)


def test_旧会话归位与cwd修正与种子(tmp_path, monkeypatch):
    monkeypatch.setenv("OGW_VISION_MODEL", "glm-5.3-flash")
    db = tmp_path / "db.sqlite"
    run(db, "e006")  # 先到项目制,造旧数据
    eng = sa.create_engine(f"sqlite:///{db}")
    with eng.begin() as c:
        c.execute(sa.text(
            "INSERT INTO project (sender,name,cwd,executor,created_at) "
            "VALUES ('u1','默认','..','local',CURRENT_TIMESTAMP)"))
        c.execute(sa.text(
            "INSERT INTO project_session (project_id,session_id,updated_at) "
            "VALUES (1,'old-sid',CURRENT_TIMESTAMP)"))
    run(db, "e008")
    with eng.begin() as c:
        sid, title = c.execute(sa.text(
            "SELECT cc_session_id,title FROM chat_session")).one()
        assert (sid, title) == ("old-sid", "历史会话")
        ptr = c.execute(sa.text(
            "SELECT current_session_id FROM project WHERE id=1")).scalar()
        assert ptr is not None
        cwd = c.execute(sa.text("SELECT cwd FROM project WHERE id=1")).scalar_one()
        assert Path(cwd).is_absolute() and cwd.endswith("work/p1")
        assert Path(cwd).is_dir()
        seed = c.execute(sa.text(
            "SELECT litellm_model,enabled FROM model_config "
            "WHERE alias='glm-5.3-flash'")).one()
        assert seed == ("openai/glm-5.3-flash", 0)  # 停用:运行时退 env 直连
        left = c.execute(sa.text(
            "SELECT name FROM sqlite_master WHERE name='project_session'")).first()
        assert left is None  # 旧表已删
    eng.dispose()
```

- [ ] **Step 3: 跑测试确认失败**（`uv run pytest tests/unit/test_e008_migration.py -q`，Expected: FAIL 于 `no revision 'e008'`）
- [ ] **Step 4: 写迁移** `migrations/versions/e008_sessions_models.py`

```python
"""多会话与模型目录:chat_session/model_config + 项目当前会话指针 + 流水会话维度。

数据迁移:旧 project_session(单槽位)逐行升格为 chat_session 并回指;
相对 cwd(遗留 '..')修正为 work/p{pid} 绝对路径;env 模型值落停用种子条目。
env 种子停用的理由:运行时只认启用条目,无启用即退回 env 直连——升级零变化。

Revision ID: e008
Revises: e007
Create Date: 2026-09-23
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e008"
down_revision: str | None = "e007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "chat_session",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("project.id"),
                  nullable=False, index=True),
        sa.Column("title", sa.String(64), nullable=False, server_default=""),
        sa.Column("cc_session_id", sa.String(128), nullable=True),
        sa.Column("model_alias", sa.String(64), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_table(
        "model_config",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("alias", sa.String(64), nullable=False, unique=True),
        sa.Column("litellm_model", sa.String(128), nullable=False),
        sa.Column("base_url", sa.String(256), nullable=True),
        sa.Column("api_key", sa.String(256), nullable=True),
        sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("is_vision", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("remark", sa.String(128), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.add_column("project",
                  sa.Column("current_session_id", sa.Integer(), nullable=True))
    op.add_column("message_record",
                  sa.Column("session_id", sa.Integer(), nullable=True, index=True))

    # -- 数据迁移 ---------------------------------------------------------
    conn = op.get_bind()
    from config import Settings
    work_root = Settings().db_path.parent / "work"
    rows = conn.execute(sa.text(
        "SELECT project_id, session_id FROM project_session")).fetchall()
    for pid, sid in rows:
        csid = conn.execute(sa.text(
            "INSERT INTO chat_session (project_id,title,cc_session_id,"
            "created_at,updated_at) VALUES (:p,'历史会话',:s,CURRENT_TIMESTAMP,"
            "CURRENT_TIMESTAMP) RETURNING id"), {"p": pid, "s": sid}).scalar()
        conn.execute(sa.text(
            "UPDATE project SET current_session_id=:c WHERE id=:p"),
            {"c": csid, "p": pid})
    for (pid, cwd) in conn.execute(sa.text("SELECT id,cwd FROM project")).fetchall():
        if not cwd or not Path_isabs(cwd):
            fixed = work_root / f"p{pid}"
            fixed.mkdir(parents=True, exist_ok=True)
            conn.execute(sa.text("UPDATE project SET cwd=:c WHERE id=:p"),
                         {"c": str(fixed), "p": pid})
    seeds: list[tuple[str, bool, bool]] = []
    import os
    if os.environ.get("OGW_VISION_MODEL", "").strip():
        v = os.environ["OGW_VISION_MODEL"].strip()
        seeds.append((v, False, True))
    if os.environ.get("OGW_CLAUDE_MODEL", "").strip():
        seeds.append((os.environ["OGW_CLAUDE_MODEL"].strip(), True, False))
    for alias, is_default, is_vision in seeds:
        conn.execute(sa.text(
            "INSERT INTO model_config (alias,litellm_model,is_default,is_vision,"
            "enabled,remark,created_at,updated_at) VALUES (:a,:m,:d,:v,0,"
            "'env 迁移种子',CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)"),
            {"a": alias, "m": f"openai/{alias}", "d": is_default, "v": is_vision})
    op.drop_table("project_session")
    op.execute(sa.text("DROP TABLE IF EXISTS conversation"))
    op.execute(sa.text("DROP TABLE IF EXISTS user_pack"))


def Path_isabs(p: str) -> bool:
    return p.startswith("/")


def downgrade() -> None:
    op.execute(sa.text("DROP TABLE IF EXISTS model_config"))
    op.create_table(
        "project_session",
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("project.id"),
                  primary_key=True),
        sa.Column("session_id", sa.String(128), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.drop_column("message_record", "session_id")
    op.drop_column("project", "current_session_id")
    op.drop_table("chat_session")
```

注意：`Path_isabs` 内联在模块级（简单字符串判断，避免 import 顺序问题）；`Settings()` 在函数内 import 以兼容 alembic env 的 sys.path 注入。

- [ ] **Step 5: 跑迁移测试 + 全量**（Expected: 全绿；随后 `uv run pytest tests/unit -q` 无回归）
- [ ] **Step 6: Commit** `git commit -m "feat: e008——chat_session/model_config 建表,旧单槽会话升格,流水补会话维度"`

---

### Task 3: SessionStore 端口与 SQLite 实现

**Files:**
- Create: `apps/server/src/domain/session.py`
- Modify: `apps/server/src/application/ports.py`（追加 `SessionStore` Protocol；`ProjectStore` 协议删除 `session_of/save_session/clear_sessions` 三方法——由 SessionStore 接管）
- Modify: `apps/server/src/infrastructure/repositories.py`（`SqliteProjectStore` 删掉 `session_of/save_session/clear_sessions`；新增 `SqliteSessionStore`）
- Test: `apps/server/tests/unit/test_session_store.py`

**Interfaces:**
- Produces: `ChatSession`（frozen dataclass：`id: int, project_id: int, title: str, cc_session_id: str | None = None, model_alias: str | None = None`）；
  `SqliteSessionStore(engine)` 方法见下。Task 5/6/7/10 消费。
- Consumes: Task 2 的表。

- [ ] **Step 1: 领域对象** `src/domain/session.py`

```python
"""领域值对象:会话(项目下的对话线)。纯 Python,零框架。"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ChatSession:
    id: int
    project_id: int
    title: str
    cc_session_id: str | None = None  # CC 转录 session id(--resume 锚点)
    model_alias: str | None = None  # 会话级模型覆盖;None = 跟随默认
    updated_at: str = ""  # ISO 文本;API 展示用,领域逻辑不依赖
```

- [ ] **Step 2: 端口协议**（ports.py 追加，放 `ProjectStore` 之后）

```python
class SessionStore(Protocol):
    """会话(项目下多线):微信端经 project.current_session_id 指针消费。"""

    def list_of(self, project_id: int, limit: int = 20) -> list[ChatSession]: ...
    def get(self, session_id: int) -> ChatSession | None: ...
    def create(self, project_id: int, title: str = "") -> ChatSession: ...
    def current_of(self, project_id: int) -> ChatSession | None: ...
    def set_current(self, project_id: int, chat_session_id: int) -> bool: ...
    def ensure_current(self, project_id: int, title_hint: str = "") -> ChatSession:
        """无指针/指针失效则建新会话并设当前;返回当前会话。"""
        ...
    def save_cc_session(
        self, chat_session_id: int, cc_session_id: str, title_hint: str = ""
    ) -> None:
        """回写 --resume 锚点;title 为空且首条时用 title_hint 截 20 字补题。"""
        ...
    def rename(self, session_id: int, title: str) -> bool: ...
    def set_model(self, session_id: int, alias: str | None) -> bool: ...
    def clear_all(self) -> None: ...  # 换绑:作废全部会话(连行删除)
```

- [ ] **Step 3: 写失败测试** `tests/unit/test_session_store.py`

```python
"""SessionStore:CRUD + 当前指针 + 首条补题。内存 SQLite,零外部依赖。"""
import pytest
from sqlalchemy import create_engine

from infrastructure.db import make_engine  # 若无此工厂则 create_engine("sqlite://")
from infrastructure.repositories import Base, SqliteSessionStore


@pytest.fixture()
def store():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    return SqliteSessionStore(engine)


def test_建会话与指针(store):
    s = store.create(1, "调研")
    assert store.set_current(1, s.id) is True
    assert store.current_of(1).id == s.id


def test_ensure_current_无指针自动建线(store):
    s = store.ensure_current(1, "帮我看看登录bug")
    assert store.current_of(1).id == s.id
    assert s.cc_session_id is None


def test_指针指向别的项目会话_拒绝(store):
    s = store.create(1)
    assert store.set_current(2, s.id) is False


def test_save_cc_session_首条补题_已有题不覆盖(store):
    s = store.ensure_current(1)
    store.save_cc_session(s.id, "sid-1", title_hint="一个很长很长很长的首条消息超过二十个字符")
    got = store.get(s.id)
    assert got.cc_session_id == "sid-1"
    assert got.title == "一个很长很长很长的首条消息超过二十个"[:20]
    store.save_cc_session(s.id, "sid-2", title_hint="另一条")  # 有题不覆盖
    assert store.get(s.id).title != "另一条"


def test_改名与会话模型(store):
    s = store.create(1, "旧题")
    assert store.rename(s.id, "新题") is True
    assert store.set_model(s.id, "glm-5.3-flash") is True
    assert store.get(s.id).model_alias == "glm-5.3-flash"
    store.set_model(s.id, None)  # 清除 = 跟随默认
    assert store.get(s.id).model_alias is None


def test_列表按时间倒序限量(store):
    for i in range(5):
        store.create(1, f"s{i}")
    got = store.list_of(1, limit=3)
    assert len(got) == 3 and [s.title for s in got] == ["s4", "s3", "s2"]


def test_clear_all(store):
    store.create(1)
    store.clear_all()
    assert store.list_of(1) == []
```

（若 `infrastructure/db.py` 无内存引擎工厂，直接 `create_engine("sqlite://")` 后 `Base.metadata.create_all`。）

- [ ] **Step 4: 跑测试确认失败**（Expected: FAIL ImportError/AttributeError）
- [ ] **Step 5: 实现**（repositories.py 追加；`SqliteProjectStore` 同步删除 `session_of/save_session/clear_sessions` 三方法与 `ProjectSessionRow` 引用）

```python
class SqliteSessionStore:
    """chat_session 表:微信端指针语义(ensure_current),Web 端显式携带。"""

    def __init__(self, engine: Engine) -> None:
        Base.metadata.create_all(engine)
        self._engine = engine

    def list_of(self, project_id: int, limit: int = 20) -> list[ChatSession]:
        with Session(self._engine) as session:
            rows = session.scalars(
                select(ChatSessionRow)
                .where(ChatSessionRow.project_id == project_id)
                .order_by(ChatSessionRow.updated_at.desc(), ChatSessionRow.id.desc())
                .limit(limit)
            ).all()
        return [self._to_domain(r) for r in rows]

    def get(self, session_id: int) -> ChatSession | None:
        with Session(self._engine) as session:
            row = session.get(ChatSessionRow, session_id)
        return self._to_domain(row) if row else None

    def create(self, project_id: int, title: str = "") -> ChatSession:
        with Session(self._engine) as session:
            row = ChatSessionRow(project_id=project_id, title=title.strip()[:64])
            session.add(row)
            session.commit()
            return self._to_domain(row)

    def current_of(self, project_id: int) -> ChatSession | None:
        with Session(self._engine) as session:
            proj = session.get(ProjectRow, project_id)
            if proj is None or proj.current_session_id is None:
                return None
            row = session.get(ChatSessionRow, proj.current_session_id)
            return self._to_domain(row) if row else None

    def set_current(self, project_id: int, chat_session_id: int) -> bool:
        with Session(self._engine) as session:
            row = session.get(ChatSessionRow, chat_session_id)
            if row is None or row.project_id != project_id:
                return False
            proj = session.get(ProjectRow, project_id)
            if proj is None:
                return False
            proj.current_session_id = chat_session_id
            session.commit()
            return True

    def ensure_current(self, project_id: int, title_hint: str = "") -> ChatSession:
        cur = self.current_of(project_id)
        if cur is not None:
            return cur
        s = self.create(project_id, title_hint.strip()[:20])
        self.set_current(project_id, s.id)
        return self.get(s.id) or s

    def save_cc_session(
        self, chat_session_id: int, cc_session_id: str, title_hint: str = ""
    ) -> None:
        with Session(self._engine) as session:
            row = session.get(ChatSessionRow, chat_session_id)
            if row is None:
                return
            row.cc_session_id = cc_session_id
            if not row.title and title_hint:
                row.title = title_hint.strip()[:20]
            row.updated_at = datetime.now(UTC)
            session.commit()

    def rename(self, session_id: int, title: str) -> bool:
        with Session(self._engine) as session:
            row = session.get(ChatSessionRow, session_id)
            if row is None:
                return False
            row.title = title.strip()[:64]
            row.updated_at = datetime.now(UTC)
            session.commit()
            return True

    def set_model(self, session_id: int, alias: str | None) -> bool:
        with Session(self._engine) as session:
            row = session.get(ChatSessionRow, session_id)
            if row is None:
                return False
            row.model_alias = alias
            session.commit()
            return True

    def clear_all(self) -> None:
        with Session(self._engine) as session:
            session.query(ChatSessionRow).delete()
            session.query(ProjectRow).update({"current_session_id": None})
            session.commit()

    @staticmethod
    def _to_domain(r: ChatSessionRow) -> ChatSession:
        return ChatSession(
            id=r.id, project_id=r.project_id, title=r.title,
            cc_session_id=r.cc_session_id, model_alias=r.model_alias,
            updated_at=str(r.updated_at),
        )
```

同文件 import 区补 `from domain.session import ChatSession`。`routes.py` / `process_message.py` 此时对 `session_of` 的调用会断——**本 Task 内同步最小修复**：调用点暂改为经 `app.state`/注入的 `SqliteSessionStore`（见 Task 6 正式改造；此处先让全量测试过：`routes.py` 的 `session_of` 调用先用 `request.app.state.sessions.ensure_current(project_id).cc_session_id` 顶替并跳过 web 集成差异，`process_message.py` 同理在 Task 6 改）。若全量红，允许本 Task 先注释对应断言并在 Task 6 恢复——**禁止**：正确做法是把 main.py 组装与两个调用点在本 Task 一并切到 SessionStore（改动小：3 处），保证每 Task 全绿。

- [ ] **Step 6: 全量测试**（`uv run pytest tests/unit -q` 全绿；test_process_message 的 FakeProjects 需同步删掉 session 方法并把断言迁到新 fake——见 Task 6 Step 1 的 FakeSessionStore，可提前引入该文件）
- [ ] **Step 7: Commit** `git commit -m "feat: SessionStore——会话一等实体存储,指针语义 ensure_current"`

---

### Task 4: ModelStore 端口与 SQLite 实现

**Files:**
- Modify: `apps/server/src/application/ports.py`（追加 `ModelStore` Protocol）
- Modify: `apps/server/src/infrastructure/repositories.py`（新增 `SqliteModelStore`）
- Test: `apps/server/tests/unit/test_model_store.py`

**Interfaces:**
- Produces: `SqliteModelStore(engine)`：`list_all() -> list[ModelEntry]`、`get(model_id) -> ModelEntry | None`、`create(entry: ModelEntry) -> int`（同 alias 冲突抛 `ValueError("同名模型已存在")`）、`update(model_id, **fields)`（接受 `litellm_model/base_url/api_key/is_default/is_vision/enabled/remark`，置 `is_default=True` 时清其余行的 default，`is_vision` 同理）、`delete(model_id) -> bool`。返回的 `ModelEntry` 含 `id` 之外字段（id 由 store 内部管理，API 层单独返回）。Task 9/11 消费。
- Consumes: Task 1 的 `ModelEntry`、Task 2 的表。

- [ ] **Step 1: 端口协议**（ports.py 追加）

```python
class ModelStore(Protocol):
    """模型目录:管理台 CRUD;default/vision 应用层保证至多一个启用位。"""

    def list_all(self) -> list[ModelEntry]: ...
    def get(self, model_id: int) -> ModelEntry | None: ...
    def create(self, entry: ModelEntry) -> int: ...
    def update(self, model_id: int, **fields: object) -> bool: ...
    def delete(self, model_id: int) -> bool: ...
```

ports.py 需 `from domain.model_router import ModelEntry`（application 依赖 domain，方向合法）。

- [ ] **Step 2: 写失败测试** `tests/unit/test_model_store.py`

```python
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
    mid = store.create(ModelEntry(alias="glm", litellm_model="openai/glm-4.7"))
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
```

- [ ] **Step 3: 跑测试确认失败 → 实现 → 全绿**

实现要点：`update()` 收到 `is_default=True` 时先执行
`update(ModelConfigRow).where(ModelConfigRow.is_default).values(is_default=False)` 再置本行；`is_vision` 同理；`_to_entry(r) -> ModelEntry` 逐字段映射。

- [ ] **Step 4: Commit** `git commit -m "feat: ModelStore——模型目录 CRUD,default/vision 唯一性约束"`

---

### Task 5: 流水落库修复（project_id/session_id）

**Files:**
- Modify: `apps/server/src/application/ports.py`（`MessageLedger` 协议：`record_inbound` 加 `annotate_inbound(record_id, *, project_id, session_id)`；`record_outbound` 加 `project_id: int | None = None, session_id: int | None = None`；`list_recent` 加 `session_id: int | None = None`）
- Modify: `apps/server/src/infrastructure/repositories.py`（SqliteMessageLedger 同步实现）
- Test: 扩展 `apps/server/tests/unit/test_repositories.py`（若无此文件则新建）

**Interfaces:**
- Produces: 上述三方法签名。Task 6（调用点落库）与 Task 10（API 过滤）消费。

- [ ] **Step 1: 写失败测试**

```python
"""流水落库:project_id/session_id 维度写入与过滤。"""
from datetime import UTC, datetime

from sqlalchemy import create_engine

from domain.message import InboundMessage
from infrastructure.repositories import Base, SqliteMessageLedger


def make_ledger():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    return SqliteMessageLedger(engine)


def test_入站补维度_出站直接带():
    led = make_ledger()
    msg = InboundMessage(sender="u1", text="hi", context_token="t")
    rid = led.record_inbound(msg)
    led.annotate_inbound(rid, project_id=1, session_id=9)
    led.record_outbound(in_reply_to=rid, sender="u1", text="ok", status="replied",
                        project_id=1, session_id=9)
    rows = led.list_recent(limit=10, project_id=1, session_id=9)
    assert len(rows) == 2 and all(r.text in {"hi", "ok"} for r in rows)
    assert led.list_recent(limit=10, project_id=2) == []


def test_旧调用不传新参_不炸():
    led = make_ledger()
    rid = led.record_inbound(InboundMessage(sender="u1", text="hi", context_token="t"))
    led.record_outbound(in_reply_to=rid, sender="u1", text="ok", status="replied")
    assert len(led.list_recent(limit=10)) == 2
```

- [ ] **Step 2: 失败 → 实现**（`annotate_inbound`：`UPDATE message_record SET project_id=?, session_id=? WHERE id=?`；`record_outbound` 构造行时带上两个可选参数；`list_recent` 仿 `project_id` 过滤加 `session_id`）
- [ ] **Step 3: 全量 + Commit** `git commit -m "fix: 流水落库补 project/session 维度——项目流水过滤不再恒空"`

---

### Task 6: ProcessMessage 主流程切到多会话 + 模型解析

**Files:**
- Modify: `apps/server/src/application/process_message.py`
- Modify: `apps/server/src/main.py`（组装：注入 sessions/models）
- Test: `apps/server/tests/unit/test_process_message.py`（改造 Fake）

**Interfaces:**
- Consumes: Task 1 `resolve_model`、Task 3 `SessionStore`、Task 4 `ModelStore`、Task 5 ledger 新签名。
- Produces: `ProcessMessage.__init__` 新增 kwargs：`sessions: SessionStore`、`models: ModelStore | None = None`、`env_default_model: str = ""`、`env_vision_model: str = ""`（替代原 `vision_model`，后者删除）。主流程语义：
  `session = sessions.ensure_current(project.id, title_hint=parsed.prompt)` →
  `model = resolve_model(models.list_all() if models else [], session_alias=session.model_alias, has_attachments=bool(msg.attachments), env_default=..., env_vision=...)` →
  `run(..., session_id=session.cc_session_id, model=model)` →
  `if result.session_id: sessions.save_cc_session(session.id, result.session_id, title_hint=parsed.prompt)` →
  落账 `annotate_inbound(in_id, project_id=project.id, session_id=session.id)` 与 `record_outbound(..., project_id=project.id, session_id=session.id)`。

- [ ] **Step 1: 测试先行——改造 fake 并新增用例**

`test_process_message.py`：`FakeProjects` 删除 `sessions` dict 与 `session_of/save_session/clear_sessions`；新增：

```python
class FakeSessions:
    """SessionStore fake:内存会话表 + 项目指针。"""

    def __init__(self) -> None:
        self.next_id = 1
        self.rows: dict[int, dict] = {}  # id -> {project_id,title,cc,model}
        self.pointer: dict[int, int] = {}  # project_id -> chat_session_id

    def _dom(self, i):
        from domain.session import ChatSession
        r = self.rows[i]
        return ChatSession(id=i, project_id=r["project_id"], title=r["title"],
                           cc_session_id=r["cc"], model_alias=r["model"],
                           updated_at="")

    def list_of(self, project_id, limit=20):
        return [self._dom(i) for i, r in self.rows.items()
                if r["project_id"] == project_id][:limit]

    def get(self, i):
        return self._dom(i) if i in self.rows else None

    def create(self, project_id, title=""):
        i = self.next_id
        self.next_id += 1
        self.rows[i] = {"project_id": project_id, "title": title, "cc": None,
                        "model": None}
        return self._dom(i)

    def current_of(self, project_id):
        i = self.pointer.get(project_id)
        return self._dom(i) if i in self.rows else None

    def set_current(self, project_id, chat_session_id):
        if self.rows.get(chat_session_id, {}).get("project_id") != project_id:
            return False
        self.pointer[project_id] = chat_session_id
        return True

    def ensure_current(self, project_id, title_hint=""):
        cur = self.current_of(project_id)
        if cur is not None:
            return cur
        s = self.create(project_id, title_hint[:20])
        self.set_current(project_id, s.id)
        return s

    def save_cc_session(self, chat_session_id, cc_session_id, title_hint=""):
        r = self.rows.get(chat_session_id)
        if r:
            r["cc"] = cc_session_id
            if not r["title"] and title_hint:
                r["title"] = title_hint[:20]

    def rename(self, i, title):
        if i in self.rows:
            self.rows[i]["title"] = title
            return True
        return False

    def set_model(self, i, alias):
        if i in self.rows:
            self.rows[i]["model"] = alias
            return True
        return False

    def clear_all(self):
        self.rows.clear()
        self.pointer.clear()


class FakeModels:
    def __init__(self, *entries):
        self.entries = list(entries)

    def list_all(self):
        return self.entries
```

构造辅助改：

```python
def make_pm(**kw) -> tuple[ProcessMessage, dict]:
    """默认接线;返回 (用例, 收集器)。"""
```

沿用现有测试的 Fake ledger/replier 组装方式，`sessions=FakeSessions()`、`models=kw.pop("models", FakeModels())`。新增用例：

```python
async def test_同项目第二次执行_resume的是会话cc锚点():
    # 第一次:新会话无锚点;执行后锚点回写
    # 第二次:同项目走同一 chat_session,cc 锚点透传给 runner
    ...  # 断言 fake_claude.session_ids == [None, "sess-1"]


async def test_会话模型覆盖透传runner():
    # sessions.set_model(当前会话, "m-fast");models 给启用条目
    # 断言 fake_claude.models == ["m-fast"]


async def test_无条目env视觉路由_存量零变化():
    # models=FakeModels();env_vision_model="glm-5.3-flash";msg 带附件
    # 断言 fake_claude.models == ["glm-5.3-flash"];不带附件时为 [None]


async def test_首条消息截二十字为会话标题():
    # 执行后 sessions.rows[当前id]["title"] == prompt[:20]
```

存量用例里 `projects.save_session` 断言全部迁移为 FakeSessions 锚点断言；`vision_model=` 构造参数改 `env_vision_model=`。

- [ ] **Step 2: 跑测试确认失败** → **Step 3: 实现 process_message.py**

主流程 diff（`execute` 内，行号基于现状 89-116 区域）：

```python
            project, rest_tags = self._resolve_project(msg.sender, parsed.tags)
            owned = self._packs.packs_of(project.id) if self._packs else []
            selection = self._skill_router.select(parsed.prompt, owned, rest_tags)
            prompt = self._compose_prompt(selection.prompt, msg.attachments)
            session = self._sessions.ensure_current(project.id, parsed.prompt)
            model = resolve_model(
                self._models.list_all() if self._models else [],
                session_alias=session.model_alias,
                has_attachments=bool(msg.attachments),
                env_default=self._env_default_model,
                env_vision=self._env_vision_model,
            )
            self._ledger.annotate_inbound(in_id, project_id=project.id, session_id=session.id)
            result = await self._run_with_heartbeat(
                msg, session.cc_session_id, prompt, selection.packs, project.cwd, model
            )
            if result.session_id:
                self._sessions.save_cc_session(
                    session.id, result.session_id, title_hint=parsed.prompt
                )
```

其后 `record_outbound` 两处（成功路径 + `_handle_command` 内通用路径不动——命令无 session 语义）成功路径补 `project_id=project.id, session_id=session.id`。`__init__` 按 Interfaces 块改；`_make_plan`/`_execute_plan` 不动（Plan 会话独立，spec 维持现状）。

- [ ] **Step 4: main.py 组装**

```python
    sessions = SqliteSessionStore(engine)
    models = SqliteModelStore(engine)
    process_message = ProcessMessage(
        ...,
        sessions=sessions,
        models=models,
        env_default_model=settings.claude_model,
        env_vision_model=settings.vision_model,
    )
    app.state.sessions = sessions
    app.state.models = models
```

`routes.py` 的 `/api/chat` 与 `/api/projects` 的 `has_session` 临时切法：`projects.session_of(pid)` → `sessions.current_of(pid) is not None and sessions.current_of(pid).cc_session_id is not None`（正式改造在 Task 10）；`/api/logout` 的 `projects.clear_sessions()` → `sessions.clear_all()`。

- [ ] **Step 5: 全量 + ruff + mypy + Commit** `git commit -m "feat: 主流程切多会话——ensure_current 指针 + resolve_model 三级解析"`

---

### Task 7: 微信命令 /新会话 /会话 /模型 + 回数字选择

**Files:**
- Create: `apps/server/src/application/pending_choices.py`
- Modify: `apps/server/src/domain/message_router.py`（`_KNOWN_SLASH` 加三词）
- Modify: `apps/server/src/application/process_message.py`（命令分支 + 数字消费）
- Test: `apps/server/tests/unit/test_pending_choices.py` + 扩展 `test_process_message.py`、`test_message_router.py`

**Interfaces:**
- Produces: `PendingChoices(ttl_sec=120.0)`：`offer(sender, kind, values: list[str | None], labels: list[str]) -> str`（返回可直接发送的菜单文本，`values[0]` 恒为 None=取消/清除）、`take(sender, text) -> tuple[str, str | None] | None`（纯数字且有待选且未过期才命中，返回 `(kind, value)`）。
  命令词法：`新会话→new_session`、`会话→sessions`、`模型→model`。
- Consumes: Task 3 `SessionStore`、Task 4 `ModelStore`、Task 6 ProcessMessage。

- [ ] **Step 1: 写 pending_choices 失败测试**

```python
"""回数字选择:内存态、120s TTL、纯数字消费。"""
import time

from application.pending_choices import PendingChoices


def test_offer返回菜单_take消费():
    pc = PendingChoices()
    menu = pc.offer("u1", "session", [None, "s1", "s2"], ["取消", "线1", "线2"])
    assert "1." in menu and "线1" in menu
    assert pc.take("u1", "2") == ("session", "s2")
    assert pc.take("u1", "2") is None  # 消费即清


def test_非纯数字不消费_他人不串():
    pc = PendingChoices()
    pc.offer("u1", "model", [None, "m1"], ["取消", "快"])
    assert pc.take("u1", "2 个文件") is None
    assert pc.take("u2", "1") is None
    assert pc.take("u1", "0") == ("model", None)


def test_过期作废():
    pc = PendingChoices(ttl_sec=0.05)
    pc.offer("u1", "model", [None, "m1"], ["取消", "快"])
    time.sleep(0.1)
    assert pc.take("u1", "1") is None
```

- [ ] **Step 2: 失败 → 实现** `src/application/pending_choices.py`

```python
"""回数字选择的内存态:一次展示,两分钟内回纯数字消费,过期作废。

重启丢失无妨(菜单重发即可);单写者假设与聚合器一致。
"""
from __future__ import annotations

import time

_MENU_HEADER = {"session": "💬 当前项目的会话:", "model": "🧠 可用模型:"}
_MENU_TAIL = {"session": "回数字切换,0 取消", "model": "回数字设为当前会话模型,0 跟随默认"}


class PendingChoices:
    def __init__(self, ttl_sec: float = 120.0) -> None:
        self._ttl = ttl_sec
        self._pending: dict[str, tuple[str, list[str | None], float]] = {}

    def offer(self, sender: str, kind: str,
              values: list[str | None], labels: list[str]) -> str:
        self._pending[sender] = (kind, values, time.monotonic())
        lines = [_MENU_HEADER.get(kind, "选择:")]
        lines += [f"{i}. {label}" for i, label in enumerate(labels)]
        lines.append(f"{_MENU_TAIL.get(kind, '')}({int(self._ttl / 60)} 分钟内有效)")
        return "\n".join(lines)

    def take(self, sender: str, text: str) -> tuple[str, str | None] | None:
        hit = self._pending.get(sender)
        if hit is None or not text.isdigit():
            return None
        kind, values, at = hit
        if time.monotonic() - at > self._ttl:
            del self._pending[sender]
            return None
        n = int(text)
        if n >= len(values):
            return None
        del self._pending[sender]
        return kind, values[n]
```

- [ ] **Step 3: 词法测试 + 实现**（test_message_router.py 加：`parse("/新会话").slash == "new_session"`、`"/会话"→"sessions"`、`"/模型"→"model"`、`"/会话 2".slash_arg == "2"`——slash_arg 带参直切也支持；`_KNOWN_SLASH` 加 `"新会话": "new_session", "会话": "sessions", "模型": "model"`）

- [ ] **Step 4: ProcessMessage 接命令**（用例先行，至少覆盖：`/新会话` 建线移指针回复；`/会话` 列表含 ●当前标记；`/会话 2` 直切；`/模型` 菜单后回 `1` 设当前会话模型、回 `0` 清除；纯数字无待选时正常透传给 CC）

`execute` 顶部（plan 劫持之后、`parse` 之前）插入：

```python
            picked = self._choices.take(msg.sender, msg.text.strip())
            if picked is not None:
                await self._apply_choice(msg, in_id, picked)
                return "replied"
```

`_handle_command` 加分支（`current = self._projects.ensure_default(msg.sender)` 在方法开头已有 `projects` 列表，补 current）：

```python
        elif parsed.slash == "new_session":
            session = self._sessions.create(current.id, parsed.slash_arg[:20] or "新会话")
            self._sessions.set_current(current.id, session.id)
            text = f"✅ 已开新会话 #{session.id},直接发消息即可。"
        elif parsed.slash == "sessions":
            if parsed.slash_arg.isdigit():
                text = self._pick_session(msg.sender, current.id, int(parsed.slash_arg))
            else:
                text = self._list_sessions(current.id)
        elif parsed.slash == "model":
            text = self._model_menu(msg.sender) if not parsed.slash_arg.isdigit() \
                else self._pick_model(msg.sender, current.id, int(parsed.slash_arg))
```

辅助方法：

```python
    def _list_sessions(self, sender: str, project_id: int) -> str:
        cur = self._sessions.current_of(project_id)
        rows = self._sessions.list_of(project_id, limit=10)
        if not rows:
            return "还没有会话;发 /新会话 开一条,或直接说事我自动开。"
        values: list[str | None] = [None]
        labels = ["取消"]
        for s in rows:
            mark = "● " if cur and s.id == cur.id else ""
            hist = "有历史" if s.cc_session_id else "新"
            values.append(str(s.id))
            labels.append(f"{mark}{s.title or '未命名'}({hist})")
        return self._choices.offer(sender, "session", values, labels)

    def _model_menu(self, sender: str) -> str:
        entries = [e for e in self._models.list_all() if e.enabled] if self._models else []
        if not entries:
            return "管理台还没配模型;到「模型」页添加后即可切换。"
        values: list[str | None] = [None]
        labels = ["跟随默认"]
        for e in entries:
            tags = ("默认" if e.is_default else "") + ("视觉" if e.is_vision else "")
            values.append(e.alias)
            labels.append(f"{e.alias} {tags} {e.remark}".rstrip())
        return self._choices.offer(sender, "model", values, labels)

    async def _apply_choice(self, msg, in_id: int, picked: tuple[str, str | None]) -> None:
        kind, value = picked
        if kind == "session":
            current = self._projects.ensure_default(msg.sender)
            text = self._pick_session(msg.sender, current.id, int(value)) if value \
                else "已取消。"
        else:
            current = self._projects.ensure_default(msg.sender)
            s = self._sessions.ensure_current(current.id)
            if value:
                self._sessions.set_model(s.id, value)
                text = f"✅ 本会话模型已切为 {value}。"
            else:
                self._sessions.set_model(s.id, None)
                text = "✅ 本会话已跟随默认模型。"
        await self._replier.reply(msg, text)
        self._ledger.record_outbound(in_reply_to=in_id, sender=msg.sender, text=text,
                                     status="replied", sender_name=msg.sender_name)

    def _pick_session(self, sender: str, project_id: int, n: int) -> str:
        rows = self._sessions.list_of(project_id, limit=10)
        if not 1 <= n <= len(rows):
            return "序号超范围,重发 /会话 看列表。"
        s = rows[n - 1]
        self._sessions.set_current(project_id, s.id)
        tail = ",接着上回聊" if s.cc_session_id else ""
        return f"✅ 已切到「{s.title or '未命名'}」{tail}。"
```

（`_list_sessions` 的 `offer` 第一个参数改为 `sender: str` 传入；`_pick_model(sender, project_id, n)` 仿 `_pick_session`：取 `[e for e in list_all() if e.enabled][n-1].alias` 设当前会话模型。）`__init__` 加 `self._choices = PendingChoices()`（无需注入，直接内建）。

- [ ] **Step 5: 全量 + Commit** `git commit -m "feat: 微信多会话与模型命令——/新会话 /会话 /模型 回数字切换"`

---

### Task 8: claude_runner 网关 env 绑定

**Files:**
- Modify: `apps/server/src/application/ports.py`（追加 `ModelGateway` Protocol）
- Modify: `apps/server/src/infrastructure/claude_runner.py`
- Test: 扩展 `apps/server/tests/unit/test_claude_cli_runner.py`

**Interfaces:**
- Produces: `ModelGateway` Protocol（ports.py）：

```python
class ModelGateway(Protocol):
    """LLM 网关:CC 经它访问任意 provider;未运行时 runner 降级直连。"""

    def is_running(self) -> bool: ...
    def base_url(self) -> str: ...
    def api_key(self) -> str: ...
```

  `ClaudeCliRunner.__init__(self, settings, *, gateway: ModelGateway | None = None)`。
- Semantics: `model` 非空且网关运行 → 子进程 env 注入 `ANTHROPIC_BASE_URL/ANTHROPIC_API_KEY`（合并 os.environ）+ `--model`；`model` 非空但网关未运行 → 记 ERROR、**降级为不传 model 直连**；`model` 空 → 维持现状（`--model` 仅当 `settings.claude_model` 有值）。

- [ ] **Step 1: 写失败测试**

```python
class FakeGateway:  # 放测试文件顶部
    def __init__(self, running: bool = True) -> None:
        self.running = running

    def is_running(self) -> bool:
        return self.running

    def base_url(self) -> str:
        return "http://127.0.0.1:4600"

    def api_key(self) -> str:
        return "sk-master"


async def test_有模型且网关运行_注入env且传model(monkeypatch):
    calls = make_runner(monkeypatch, [FakeProc(0, stdout=OK_JSON)])
    envs: list[object] = []
    real_exec = asyncio.create_subprocess_exec

    async def spy_exec(*args, **kwargs):
        envs.append(kwargs.get("env"))
        return await real_exec(*args, **kwargs)
    # make_runner 已替换 exec;此处改 make_runner 的 fake_exec 记录 kwargs:
    # 简化——直接扩展 make_runner 让 fake_exec 记录 kwargs["env"]
    r = ClaudeCliRunner(settings(), gateway=FakeGateway())
    await r.run("问题", model="glm")
    argv = calls[0]
    assert argv[argv.index("--model") + 1] == "glm"
    assert envs[0] and envs[0]["ANTHROPIC_BASE_URL"] == "http://127.0.0.1:4600"


async def test_有模型但网关没跑_降级直连不传model(monkeypatch, caplog):
    calls = make_runner(monkeypatch, [FakeProc(0, stdout=OK_JSON)])
    r = ClaudeCliRunner(settings(), gateway=FakeGateway(running=False))
    await r.run("问题", model="glm")
    assert "--model" not in calls[0]
    assert any("网关" in r.message for r in caplog.records)


async def test_无模型_不注入env_现状不变(monkeypatch):
    ...
    assert envs[0] is None and "--model" not in calls[0]
```

（实现时把测试文件里 `make_runner` 的 `fake_exec(*args, **kwargs)` 改为记录 `kwargs.get("env")` 到返回的第二个列表，测试直接消费。）

- [ ] **Step 2: 失败 → 实现**（claude_runner.py：`import logging, os`；`logger = logging.getLogger(__name__)`；`__init__` 加 `gateway`；`_exec` 组 env：）

```python
        env: dict[str, str] | None = None
        if model and self._gateway is not None and self._gateway.is_running():
            env = {
                "ANTHROPIC_BASE_URL": self._gateway.base_url(),
                "ANTHROPIC_API_KEY": self._gateway.api_key(),
            }
        elif model:
            logger.error("模型 %s 需走网关但网关未运行,本次降级为默认模型直连", model)
            model = None
        if model or self._s.claude_model:
            args += ["--model", model or self._s.claude_model]
```

`create_subprocess_exec(...)` 加 `env={**os.environ, **env} if env else None`。

- [ ] **Step 3: 全量 + Commit** `git commit -m "feat: runner 模型-网关绑定——有模型走网关 env,网关失守降级直连"`

---

### Task 9: LiteLLM 网关基础设施 + 组装

**Files:**
- Create: `apps/server/src/infrastructure/model_gateway.py`
- Modify: `apps/server/src/config.py`（加 `gateway_port: int = 4600`）
- Modify: `apps/server/pyproject.toml`（`[project.optional-dependencies] gateway = ["litellm[proxy]>=1.65.0"]`）
- Modify: `apps/server/src/main.py`（lifespan 启停）
- Test: `apps/server/tests/unit/test_model_gateway.py`

**Interfaces:**
- Produces: `LitellmGateway(settings, models: ModelStore)`：
  `async start() -> None`（无启用条目则 state=off 直接返回；渲染 `data/litellm.yaml` chmod 600；spawn `[sys.executable, "-m", "litellm", "--config", yaml, "--host", "127.0.0.1", "--port", str(port), "--master_key", key]`；轮询 `GET /health/liveliness` 至就绪，上限 30s；litellm 未安装 → state=off 并 ERROR 日志）、
  `async restart() -> None`、`async stop() -> None`、`is_running() -> bool`、`base_url() -> str`（`http://127.0.0.1:{port}`）、`api_key() -> str`（每次 start `secrets.token_hex(16)`，不落盘）、`state() -> str`（off|starting|running|failed）。
- Consumes: Task 4 ModelStore、Task 8 注入 runner。

- [ ] **Step 1: 写失败测试**（不依赖真 litellm；子进程与 httpx 全 mock）

```python
"""网关生命周期:yaml 渲染 + 子进程托管 + 就绪轮询(全 mock,零真进程)。"""
import asyncio

import pytest

from config import Settings
from domain.model_router import ModelEntry
from infrastructure.model_gateway import LitellmGateway


class FakeModelStore:
    def __init__(self, *entries):
        self.entries = list(entries)

    def list_all(self):
        return self.entries


def gw(tmp_path, entries) -> LitellmGateway:
    s = Settings(db_path=tmp_path / "db.sqlite")
    return LitellmGateway(s, FakeModelStore(*entries))


def test_yaml渲染含启用条目与master_key(tmp_path):
    g = gw(tmp_path, [ModelEntry(alias="glm", litellm_model="openai/glm-4.7",
                                 api_key="sk-1", base_url="https://api.z.ai/api/public")])
    text = g._render_yaml()
    assert "model_name: glm" in text and "openai/glm-4.7" in text
    assert "api_key: sk-1" in text and "api_base: https://api.z.ai/api/public" in text
    assert g._master_key  # 生成过 master key


def test_yaml含drop_params与停用排除(tmp_path):
    g = gw(tmp_path, [ModelEntry(alias="on", litellm_model="x"),
                      ModelEntry(alias="off", litellm_model="y", enabled=False)])
    text = g._render_yaml()
    assert "model_name: on" in text and "model_name: off" not in text
    assert "drop_params: true" in text


async def test_无启用条目_start直接off(tmp_path):
    g = gw(tmp_path, [])
    await g.start()
    assert g.state() == "off" and g.is_running() is False


async def test_start就绪后running_stop后off(tmp_path, monkeypatch):
    g = gw(tmp_path, [ModelEntry(alias="on", litellm_model="x")])
    procs: list[object] = []

    async def fake_spawn(gw_self, args):
        procs.append(args)
        return True

    async def fake_healthy(url):
        return True

    monkeypatch.setattr(LitellmGateway, "_spawn", fake_spawn)
    monkeypatch.setattr(LitellmGateway, "_wait_healthy", fake_healthy)
    await g.start()
    assert g.state() == "running" and g.is_running() is True
    assert procs and "-m" in procs[0] and "litellm" in procs[0]
    await g.stop()
    assert g.is_running() is False
```

（`_render_yaml/_spawn/_wait_healthy/_master_key` 是实现的内部方法名，测试据此 mock；`fake_spawn(self, args)` 返回是否成功。）

- [ ] **Step 2: 失败 → 实现** `src/infrastructure/model_gateway.py`

```python
"""LiteLLM 网关:server 托管子进程,CC 经 127.0.0.1 端口访问任意 provider。

设计稿 §6:无启用条目不启动(升级零变化);CRUD 后 restart;
随 server 生命周期退出;master key 内存态不落盘。
"""
from __future__ import annotations

import asyncio
import logging
import secrets
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import httpx
import yaml

if TYPE_CHECKING:
    from application.ports import ModelStore
    from config import Settings

logger = logging.getLogger(__name__)


class LitellmGateway:
    def __init__(self, settings: Settings, models: ModelStore) -> None:
        self._s = settings
        self._models = models
        self._proc: asyncio.subprocess.Process | None = None
        self._state = "off"  # off | starting | running | failed
        self._master_key = ""

    def state(self) -> str:
        return self._state

    def is_running(self) -> bool:
        return self._state == "running" and self._proc is not None

    def base_url(self) -> str:
        return f"http://127.0.0.1:{self._s.gateway_port}"

    def api_key(self) -> str:
        return self._master_key

    def enabled_entries(self) -> list:
        return [e for e in self._models.list_all() if e.enabled]

    def _render_yaml(self) -> str:
        if not self._master_key:
            self._master_key = secrets.token_hex(16)
        model_list = []
        for e in self.enabled_entries():
            params: dict[str, str] = {"model": e.litellm_model}
            if e.api_key:
                params["api_key"] = e.api_key
            if e.base_url:
                params["api_base"] = e.base_url
            model_list.append({"model_name": e.alias, "litellm_params": params})
        return yaml.safe_dump(
            {"model_list": model_list,
             "litellm_settings": {"drop_params": True}},
            allow_unicode=True,
        )

    async def start(self) -> None:
        if not self.enabled_entries():
            self._state = "off"
            return
        try:
            import litellm  # noqa: F401  可选依赖探测
        except ImportError:
            logger.error("litellm 未安装:uv pip install -e '.[gateway]' 后重启网关")
            self._state = "off"
            return
        self._state = "starting"
        path = Path(self._s.db_path).parent / "litellm.yaml"
        path.write_text(self._render_yaml(), encoding="utf-8")
        path.chmod(0o600)
        args = [sys.executable, "-m", "litellm", "--config", str(path),
                "--host", "127.0.0.1", "--port", str(self._s.gateway_port),
                "--master_key", self._master_key]
        if not await self._spawn(args):
            self._state = "failed"
            return
        if not await self._wait_healthy(f"{self.base_url()}/health/liveliness"):
            await self.stop()
            self._state = "failed"
            logger.error("网关 30s 内未就绪,标记 failed;CC 将降级直连")
            return
        self._state = "running"
        logger.info("LiteLLM 网关就绪 %s(%d 个模型)", self.base_url(),
                    len(self.enabled_entries()))

    async def restart(self) -> None:
        await self.stop()
        await self.start()

    async def stop(self) -> None:
        if self._proc is not None:
            self._proc.terminate()
            with __import__("contextlib").suppress(Exception):
                await asyncio.wait_for(self._proc.wait(), timeout=5)
            self._proc = None
        if self._state in ("running", "starting"):
            self._state = "off"

    async def _spawn(self, args: list[str]) -> bool:
        try:
            self._proc = await asyncio.create_subprocess_exec(
                *args, stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL)
            return True
        except (OSError, FileNotFoundError) as e:
            logger.error("网关子进程启动失败: %s", e)
            return False

    async def _wait_healthy(self, url: str, timeout: float = 30.0) -> bool:
        deadline = asyncio.get_event_loop().time() + timeout
        while asyncio.get_event_loop().time() < deadline:
            try:
                async with httpx.AsyncClient() as c:
                    r = await c.get(url, timeout=1.0)
                if r.status_code < 500:
                    return True
            except httpx.HTTPError:
                pass
            await asyncio.sleep(0.5)
        return False
```

（`stop()` 里 `__import__("contextlib")` 改为文件顶部正常 `import contextlib` 后使用——写成规范形式。`pyproject.toml` 的 `[project.optional-dependencies]` 块如上；`uv add --optional gateway "litellm[proxy]>=1.65.0"` 或手改。）

- [ ] **Step 3: main.py 组装**

```python
    from infrastructure.model_gateway import LitellmGateway
    gateway = LitellmGateway(settings, models)
    await gateway.start()          # lifespan 内,bridge.boot() 之前
    ...
    process_message = ProcessMessage(..., claude=ClaudeCliRunner(settings, gateway=gateway), ...)
    app.state.gateway = gateway
    # finally 块:task.cancel() 之后加 await gateway.stop()
```

- [ ] **Step 4: 全量 + Commit** `git commit -m "feat: LiteLLM 网关内嵌——无启用条目不启动,CRUD 热重启,失守降级直连"`

---

### Task 10: 会话 API + /api/chat 对齐 + history 改造

**Files:**
- Modify: `apps/server/src/api/schemas.py`（`ChatIn` 加 `session_id: int | None = None`；新增 `SessionItem`、`SessionPatchIn`）
- Modify: `apps/server/src/api/routes.py`
- Test: `apps/server/tests/unit/test_api_sessions.py`（httpx ASGI + 内存库；若项目无 API 测试基建则建最小 TestClient 夹具）

**Interfaces:**
- Produces（全部沿用 `_admin` 鉴权与现有 code 风格）：
  - `GET /api/projects/{pid}/sessions -> list[SessionItem]`（`id,title,has_history,model_alias,is_current,updated_at`）
  - `POST /api/projects/{pid}/sessions?title=` → 新建（**不移动指针**），返回 SessionItem
  - `PATCH /api/sessions/{sid}`（body `{"title"?,"model_alias"?}`，`model_alias: null` 清除）
  - `POST /api/projects/{pid}/sessions/{sid}/select` → 设当前
  - `GET /api/sessions/{sid}/history?limit=60` → 读该会话 cc_session_id 转录
  - `POST /api/chat`（body 加 `session_id`；执行链路带 packs + 模型解析，对齐微信）
  - `GET /api/messages` 加 `session_id` 查询参数
- Consumes: Task 3/4 store、Task 1 resolve_model。

- [ ] **Step 1: 写失败测试**（TestClient + tmp 库 + FakeClaude monkeypatch 到 `app.state.claude`；核心断言：）

```python
async def test_会话CRUD与指针():
    # POST 建线不移动指针;select 后 is_current;PATCH 改名/改模型;history 空锚点返回 []
async def test_chat带session_id走指定线():
    # 请求 body session_id=S;断言 fake_claude 收到的 resume 锚点 == S 的 cc_session_id
    # 且带 always_on 技能包(项目开通时)与模型解析结果
async def test_chat不带session_id走当前指针():
    ...
async def test_messages按session过滤():
    ...
```

- [ ] **Step 2: 失败 → 实现**（routes.py 关键代码：）

```python
@router.get("/api/projects/{project_id}/sessions", response_model=list[SessionItem])
async def sessions_list(request: Request, project_id: int) -> list[SessionItem]:
    _admin(request)
    sessions: SessionStore = request.app.state.sessions
    cur = sessions.current_of(project_id)
    return [
        SessionItem(
            id=s.id, title=s.title, has_history=s.cc_session_id is not None,
            model_alias=s.model_alias, is_current=cur is not None and s.id == cur.id,
            updated_at=s.updated_at,
        )
        for s in sessions.list_of(project_id)
    ]
```

`updated_at` 需要真实值：`ChatSession` 领域对象不加时间字段（保持纯净），`SessionItem.updated_at` 从 store 返回——把 `SessionStore.list_of` 的返回改为带时间的轻量 dict 或在 `ChatSession` 加 `updated_at: str = ""`（选后者，迁移简单，fake 同步）。

`/api/chat` 改造：

```python
    sessions_store: SessionStore = request.app.state.sessions
    if body.session_id is not None:
        session = sessions_store.get(body.session_id)
        if session is None or session.project_id != project.id:
            raise HTTPException(404, f"会话 {body.session_id} 不存在或不属于该项目")
    else:
        session = sessions_store.ensure_current(project.id, body.text)
    packs_store = request.app.state.skill_packs
    owned = packs_store.packs_of(project.id)
    models: ModelStore = request.app.state.models
    model = resolve_model(
        models.list_all(), session_alias=session.model_alias,
        has_attachments=False,  # Web 端暂无附件通道
        env_default=settings.claude_model, env_vision=settings.vision_model,
    )
    result = await claude.run(
        body.text.strip(), session_id=session.cc_session_id,
        packs=tuple(p.name for p in owned if p.always_on), cwd=project.cwd, model=model,
    )
    if result.session_id:
        sessions_store.save_cc_session(session.id, result.session_id, body.text[:20])
```

`project_history` 端点改为 `GET /api/sessions/{session_id}/history`（读 `sessions.get(sid).cc_session_id` 走 `read_history`；保留旧项目级端点 302 语义太绕，直接删旧端点——前端 Task 12 同步切换）。

- [ ] **Step 3: 全量 + ruff + Commit** `git commit -m "feat: 会话 API——CRUD/指针/历史;chat 对齐微信链路(packs+模型)"`

---

### Task 11: 模型 API（CRUD + 网关状态 + 变更热重启）

**Files:**
- Modify: `apps/server/src/api/schemas.py`（`ModelItem`、`ModelCreateIn`、`ModelPatchIn`、`ModelsResponse{gateway:{state,port}, models:[ModelItem]}`；`ModelItem` 不回传 api_key，仅 `has_key: bool`）
- Modify: `apps/server/src/api/routes.py`
- Test: `apps/server/tests/unit/test_api_models.py`

**Interfaces:**
- Produces:
  - `GET /api/models -> ModelsResponse`
  - `POST /api/models`（body ModelCreateIn；alias 冲突 409）
  - `PATCH /api/models/{id}`（部分字段；is_default/is_vision 置位走 store 的唯一性清理）
  - `DELETE /api/models/{id}`
  - 三个写操作完成后 `await gateway.restart()`（fire-and-forget 需 await，保证返回时网关状态已结算）
- Consumes: Task 4 store、Task 9 gateway。

- [ ] **Step 1: 写失败测试**（TestClient + FakeGateway 记录 restart 次数；断言 CRUD 生效、api_key 不回传、每次写后 restart 被调、409 场景。）
- [ ] **Step 2: 失败 → 实现**（routes.py，注意 `models: ModelStore = request.app.state.models`、`gateway = request.app.state.gateway`；PATCH 收 `ModelPatchIn` 的非 None 字段转 `store.update(mid, **fields)`。）
- [ ] **Step 3: 全量 + Commit** `git commit -m "feat: 模型 API——CRUD + 网关状态,写操作热重启网关"`

---

### Task 12: Web——会话 API 客户端 + ChatPage 会话树 + 模型下拉

**Files:**
- Create: `apps/web/src/lib/sessionsApi.ts`、`apps/web/src/lib/modelsApi.ts`
- Modify: `apps/web/src/pages/ChatPage.tsx`

**Interfaces:**
- Produces:
  - `sessionsApi.ts`：`ChatSession{id,project_id,title,has_history,model_alias,is_current,updated_at}`；`fetchSessions(pid)`、`createSession(pid, title?)`、`patchSession(id, body)`、`selectSession(pid, sid)`、`fetchSessionHistory(sid, limit?)`（fetch 封装仿 projectsApi.ts 的 getJson/post + NeedKeyError 处理）。
  - `modelsApi.ts`：`ModelEntryItem{id,alias,litellm_model,base_url,has_key,is_default,is_vision,enabled,remark}`、`ModelsResponse{gateway:{state,port},models}`；`fetchModels/createModel/updateModel/deleteModel`。
- ChatPage 交互（spec §8.2）：左栏项目分组 > 会话两级（项目名小标题，会话行 `title + 有历史/新` 圆点沿用现有样式；选中态高亮）；顶部「+ 新会话」按钮（createSession 后本地刷新并选中）；header 区模型下拉（fetchModels 的 enabled 条目 + 首项「跟随默认」，选中即 patchSession(selected, {model_alias})）；发送 body `{project_id, text, session_id: selectedSession.id}`；进入会话 `fetchSessionHistory(sid)` 恢复历史；移动端顶部两个下拉（项目 + 会话）。

- [ ] **Step 1: 实现两个 API 客户端**（仿 projectsApi.ts 风格，全部中文 JSDoc 一句话）
- [ ] **Step 2: 改造 ChatPage**（保留 TurnBubble/Avatar/Dot 组件与 busy 三点动效不动；状态机：`projectId -> sessionId` 两级；切换项目自动选其 current 会话或 null）
- [ ] **Step 3: 构建验证**：`cd apps/web && npm run build`（Expected: 0 error）
- [ ] **Step 4: 手工验收**（dev 代理起 server 后）：切项目拉会话列表 ✓ 新会话不移动微信指针 ✓ 发消息带 session_id ✓ 模型下拉改会话模型 ✓ 历史恢复 ✓
- [ ] **Step 5: Commit** `git commit -m "feat: 对话页会话树与模型下拉——项目>会话两级,微信网页各走各线"`

---

### Task 13: Web——模型管理页 + NAV

**Files:**
- Create: `apps/web/src/pages/ModelsPage.tsx`
- Modify: `apps/web/src/App.tsx`（View 加 `"models"`；NAV 加 `{ key: "models", label: "模型", icon: Cpu }` 在「技能包」后；lucide `Cpu` 入 import；渲染 `{view === "models" && <ModelsPage onChanged={load} />}`）

**Interfaces:**
- Produces: ModelsPage：页顶网关状态条（off 灰「未启用——添加并启用模型后自动上线」/ starting 黄 / running 绿含端口 / failed 红「已降级直连」）；模型表格（alias、litellm_model、默认/视觉徽标、启用开关、备注、操作：编辑/删除）；新增/编辑表单（alias、litellm_model、base_url、api_key（type=password）、is_default/is_vision checkbox、enabled、remark）；CRUD 后 `load()` 刷新 + gateway 状态条实时反映。样式沿用 PacksPage 的表格+表单结构与纸墨绿 token（bg-card/border-border/text-muted-foreground 等）。
- Consumes: Task 11 API、Task 12 modelsApi。

- [ ] **Step 1: 实现 ModelsPage**（仿 PacksPage.tsx 的表格/表单/提交模式；不引新依赖）
- [ ] **Step 2: App.tsx 接线 + build 通过**
- [ ] **Step 3: 手工验收**：加一条模型（openai/glm 兼容端点 + key）→ 状态条 running → 对话页下拉切它 → 微信 `/模型` 可见 ✓ 停用唯一条目 → 状态条 off、CC 回直连 ✓
- [ ] **Step 4: Commit** `git commit -m "feat: 模型管理页——CRUD/默认视觉单选/网关状态条"`

---

### Task 14: 回归验证与收尾

**Files:**
- Modify: `apps/server/tests/unit/test_process_message.py`（零变化守卫用例补齐）

**Interfaces:** 无新接口；交付验证证据。

- [ ] **Step 1: 零变化自动化守卫**（test_process_message.py：）

```python
async def test_升级零变化_无条目无env():
    # models=FakeModels();env_default/env_vision 均空
    # 断言:runner 收到 model=None;回复正常;会话自动建线(ensure_current)
    # 第二条消息 resume 第一条返回的锚点——与旧版 project_session 语义等价


async def test_升级零变化_仅env视觉路由():
    # env_vision="glm-5.3-flash";带附件 → model=env 值;不带 → None
```

- [ ] **Step 2: 全量质量门**

```bash
cd apps/server && uv run pytest tests/unit -q        # 全绿
uv run ruff check src tests && uv run mypy src        # 无新告警
cd ../web && npm run build                             # 0 error
```

- [ ] **Step 3: 迁移演练**（对生产库的副本：`cp apps/server/data/open-go-work.db /tmp/open-go-work.db.bak && cd apps/server && OGW_DB_PATH=/tmp/open-go-work.db uv run alembic upgrade head` → 检查 chat_session/指针/cwd/种子；通过后才动真库）
- [ ] **Step 4: 手工冒烟清单**（微信：普通消息零变化 / `/新会话` / `/会话` 回数字 / `/模型` 回数字 / 带附件走视觉；Web：会话树、模型切换、管理台 CRUD；网关：加模型 running、删光 off）
- [ ] **Step 5: Commit** `git commit -m "test: 多会话与模型网关零变化守卫——升级路径回归闭环"`

---

## Self-Review 记录

- **Spec 覆盖**：§3 架构(T3/6/8/9)、§4 数据模型与迁移(T2)、§5 解析与执行(T1/6/8/10)、§6 网关生命周期(T9/11)、§7 API(T10/11)、§8 微信命令(T7)与 Web(T12/13)、§9 错误处理(T8 降级/T9 failed/T7 序号越界)、§11 测试(各 Task 内联 + T14 守卫)、§12 风险缓解(T9 可选依赖/T8 降级)。§4.4 种子停用与运行时 env 回退的配合在 T1/T2 中阐明(修正了 spec 中「停用=零变化」的表述依赖)。
- **类型一致性**：`ModelEntry`/`resolve_model`(T1) 被 T4/6/9/11 消费,签名一致;`SessionStore` 方法名(T3) 与 T6/7/10 消费一致;`ModelGateway`(T8) 与 T9 实现一致;`ChatSession.updated_at`(含 ISO 文本语义)自 T3 定义起贯穿 store/fake/API。
- **占位符扫描**：无 TBD/TODO;全部代码块可直接落盘。

