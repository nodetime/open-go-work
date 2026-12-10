"""应用层单测:ProcessMessage 用例(项目制),全部端口用 fake,零 IO。

重点验证:双向流水 + 项目会话接续(同项目复用 session,跨项目隔离)
+ 斜杠命令直回 + 井号分流(项目/技能包)。
"""
import asyncio
from dataclasses import dataclass, replace

from application.ports import ClaudeExecutionError, ClaudeResult
from application.process_message import ProcessMessage
from domain.message import InboundMessage
from domain.model_router import ModelEntry
from domain.plan import PlanRequest
from domain.project import Project
from domain.reply_policy import ReplyPolicy
from domain.session import ChatSession
from domain.skill_router import SkillPack


def make_msg(text: str = "帮我调研 X", sender: str = "wxid_test") -> InboundMessage:
    return InboundMessage(sender=sender, text=text, context_token="ctx-1")


def proj(pid: int, sender: str = "wxid_test", name: str = "默认") -> Project:
    return Project(id=pid, sender=sender, name=name, cwd=f"/w/{pid}")


class FakeProjects:
    """ProjectStore fake:内存项目表 + 当前指针。"""

    def __init__(self, projects: list[Project] | None = None) -> None:
        self.projects = projects or [proj(1)]
        self.current: dict[str, int] = {}

    def projects_of(self, sender: str) -> list[Project]:
        return [p for p in self.projects if p.sender == sender]

    def ensure_default(self, sender: str) -> Project:
        mine = self.projects_of(sender)
        if not mine:
            p = Project(id=max((x.id for x in self.projects), default=0) + 1,
                        sender=sender, name="默认", cwd="/w/new")
            self.projects.append(p)
            self.current[sender] = p.id
            return p
        cur = self.current.get(sender)
        for p in mine:
            if p.id == cur:
                return p
        return mine[0]

    def create(self, sender: str, name: str, *, node_id: int | None = None,
               cwd: str | None = None) -> Project:
        p = Project(id=max((x.id for x in self.projects), default=0) + 1,
                    sender=sender, name=name, cwd=f"/w/{name}")
        self.projects.append(p)
        return p

    def find_by_name(self, sender: str, name: str) -> Project | None:
        return next((p for p in self.projects_of(sender) if p.name == name), None)

    def set_current(self, sender: str, project_id: int) -> bool:
        if any(p.id == project_id for p in self.projects_of(sender)):
            self.current[sender] = project_id
            return True
        return False


class FakeSessions:
    """SessionStore fake:内存会话表 + 项目指针。"""

    def __init__(self) -> None:
        self.next_id = 1
        self.rows: dict[int, dict] = {}  # id -> {project_id,title,cc,model}
        self.pointer: dict[int, int] = {}  # project_id -> chat_session_id

    def _dom(self, i: int) -> ChatSession:
        r = self.rows[i]
        return ChatSession(
            id=i, project_id=r["project_id"], title=r["title"],
            cc_session_id=r["cc"], model_alias=r["model"],
            permission_mode=r["mode"], updated_at="",
        )

    def list_of(self, project_id: int, limit: int = 20) -> list[ChatSession]:
        return [self._dom(i) for i in sorted(self.rows, reverse=True)  # 新线在前
                if self.rows[i]["project_id"] == project_id][:limit]

    def get(self, i: int) -> ChatSession | None:
        return self._dom(i) if i in self.rows else None

    def create(self, project_id: int, title: str = "") -> ChatSession:
        i = self.next_id
        self.next_id += 1
        self.rows[i] = {"project_id": project_id, "title": title, "cc": None,
                        "model": None, "mode": None}
        return self._dom(i)

    def current_of(self, project_id: int) -> ChatSession | None:
        i = self.pointer.get(project_id)
        return self._dom(i) if i in self.rows else None

    def set_current(self, project_id: int, chat_session_id: int) -> bool:
        if self.rows.get(chat_session_id, {}).get("project_id") != project_id:
            return False
        self.pointer[project_id] = chat_session_id
        return True

    def ensure_current(self, project_id: int, title_hint: str = "") -> ChatSession:
        cur = self.current_of(project_id)
        if cur is not None:
            return cur
        s = self.create(project_id, title_hint[:20])
        self.set_current(project_id, s.id)
        return s

    def save_cc_session(
        self, chat_session_id: int, cc_session_id: str, title_hint: str = "",
        origin: str | None = None,
    ) -> None:
        if not hasattr(self, "saved"):
            self.saved = []
        self.saved.append({"id": chat_session_id, "cc": cc_session_id,
                           "origin": origin})
        r = self.rows.get(chat_session_id)
        if r:
            r["cc"] = cc_session_id
            if not r["title"] and title_hint:
                r["title"] = title_hint[:20]

    def rename(self, i: int, title: str) -> bool:
        if i in self.rows:
            self.rows[i]["title"] = title
            return True
        return False

    def set_model(self, i: int, alias: str | None) -> bool:
        if i in self.rows:
            self.rows[i]["model"] = alias
            return True
        return False

    def set_permission_mode(self, i: int, mode: str | None) -> bool:
        if i in self.rows:
            self.rows[i]["mode"] = mode
            return True
        return False

    def clear_all(self) -> None:
        self.rows.clear()
        self.pointer.clear()


class FakeModels:
    """ModelStore fake:固定目录条目。"""

    def __init__(self, *entries: ModelEntry) -> None:
        self.entries = list(entries)

    def list_all(self) -> list[ModelEntry]:
        return self.entries


class FakeClaude:
    def __init__(self, answer: str = "答案") -> None:
        self.answer = answer
        self.prompts: list[str] = []
        self.session_ids: list[str | None] = []
        self.packs: list[tuple[str, ...]] = []
        self.cwds: list[str | None] = []
        self.models: list[str | None] = []
        self.modes: list[str | None] = []
        self.msg_uuids: list[str | None] = []  # P0 S1:对账 uuid 透传记录
        self.compacts: list[tuple[str, str | None, str | None]] = []
        self.compact_error: Exception | None = None
        self.busy = False  # rewind 防忙线
        self.closed: list[str] = []  # rewind 停笔

    def is_busy(self, session_id: str) -> bool:
        return self.busy

    async def close_session(self, session_id: str) -> None:
        self.closed.append(session_id)

    async def compact(
        self, session_id: str, *, cwd: str | None = None, model: str | None = None
    ) -> ClaudeResult:
        self.compacts.append((session_id, cwd, model))
        if self.compact_error is not None:
            raise self.compact_error
        return ClaudeResult(text="", session_id=session_id)

    async def run(
        self,
        prompt: str,
        session_id: str | None = None,
        *,
        packs: tuple[str, ...] = (),
        cwd: str | None = None,
        recorder=None,
        model: str | None = None,
        permission_mode: str | None = None,
        new_session_id: str | None = None,
        msg_uuid: str | None = None,
        approval: bool = False,
        interrupt: bool = False,
    ) -> ClaudeResult:
        self.prompts.append(prompt)
        self.session_ids.append(session_id)
        self.packs.append(packs)
        self.cwds.append(cwd)
        self.models.append(model)
        self.modes.append(permission_mode)
        self.msg_uuids.append(msg_uuid)
        return ClaudeResult(text=self.answer, session_id=f"sess-{len(self.prompts)}")


class FakePlanStore:
    """PlanStore fake:内存表 + pending 顶替。"""

    def __init__(self) -> None:
        self.next_id = 1
        self.plans: dict[int, PlanRequest] = {}

    def create_pending(
        self, sender: str, plan_text: str, session_id: str | None, cwd: str | None
    ) -> int:
        for p in self.plans.values():
            if p.sender == sender and p.status == "pending":
                self.plans[p.id] = replace(p, status="superseded")
        pid = self.next_id
        self.next_id += 1
        self.plans[pid] = PlanRequest(
            id=pid, sender=sender, plan_text=plan_text,
            session_id=session_id, cwd=cwd, status="pending",
        )
        return pid

    def active_of(self, sender: str) -> PlanRequest | None:
        for p in sorted(self.plans.values(), key=lambda x: -x.id):
            if p.sender == sender and p.status == "pending":
                return p
        return None

    def complete(self, plan_id: int, status: str) -> None:
        p = self.plans.get(plan_id)
        if p:
            self.plans[plan_id] = replace(p, status=status)


class FailingClaude:
    async def run(
        self,
        prompt: str,
        session_id: str | None = None,
        *,
        packs: tuple[str, ...] = (),
        cwd: str | None = None,
        recorder=None,
        model: str | None = None,
        permission_mode: str | None = None,
        new_session_id: str | None = None,
        msg_uuid: str | None = None,
        approval: bool = False,
        interrupt: bool = False,
    ) -> ClaudeResult:
        raise ClaudeExecutionError("claude 退出码 1: 超时")


class FakeReplier:
    def __init__(self) -> None:
        self.typing_count = 0
        self.replies: list[str] = []

    async def typing(self, msg: InboundMessage) -> None:
        self.typing_count += 1

    async def reply(self, msg: InboundMessage, text: str) -> None:
        self.replies.append(text)


class FakeSharer:
    def __init__(self, url: str | None = "https://oss/x") -> None:
        self.url = url
        self.shared: list[str] = []

    async def share(self, text: str) -> str | None:
        self.shared.append(text)
        return self.url


class FakeLedger:
    """流水端口 fake:in 递增发号,out 挂到最近一条 in 上。"""

    def __init__(self) -> None:
        self.inbound: list[InboundMessage] = []
        self.outbound: list[dict] = []
        self.annotations: list[tuple[int, int, int]] = []
        self._seq = 0
        self.finished: list[tuple[int, str, float]] = []

    def record_inbound(self, msg: InboundMessage) -> int:
        self.inbound.append(msg)
        return len(self.inbound)

    def annotate_inbound(
        self, record_id: int, *, project_id: int, session_id: int
    ) -> None:
        self.annotations.append((record_id, project_id, session_id))

    def record_outbound(self, **kwargs: object) -> int:
        self.outbound.append(kwargs)
        self._seq += 1
        return self._seq

    def finish_outbound(self, record_id: int, *, status: str, duration_sec: float = 0.0) -> None:
        self.finished.append((record_id, status, duration_sec))

    def list_recent(self, limit: int = 20, direction: str | None = None) -> list[dict]:
        return []


def make_use_case(
    policy: ReplyPolicy | None = None,
    claude=None,
    sharer=None,
    projects: FakeProjects | None = None,
    plans: FakePlanStore | None = None,
    sessions: FakeSessions | None = None,
    session_tag: bool = False,
    models: FakeModels | None = None,
    env_default_model: str = "",
    env_vision_model: str = "",
    turn_events=None,
    rewind_transcript=None,
    transcript_exists=None,
    site_service=None,
    site_base_url: str = "",
) -> tuple[
    ProcessMessage,
    FakeReplier,
    FakeClaude | FailingClaude,
    FakeSharer,
    FakeLedger,
    FakeProjects,
]:
    claude = claude or FakeClaude()
    replier, ledger = FakeReplier(), FakeLedger()
    sharer = sharer or FakeSharer()
    projects = projects or FakeProjects()
    sessions = sessions or FakeSessions()
    models = models if models is not None else FakeModels()
    uc = ProcessMessage(
        policy=policy or ReplyPolicy(max_chars=100, head_chars=20),
        claude=claude,
        replier=replier,
        sharer=sharer,
        ledger=ledger,
        projects=projects,
        sessions=sessions,
        models=models,
        env_default_model=env_default_model,
        env_vision_model=env_vision_model,
        plans=plans,
        reply_session_tag=session_tag,
        turn_events=turn_events,
        rewind_transcript=rewind_transcript,
        transcript_exists=transcript_exists,
        site_service=site_service,
        site_base_url=site_base_url,
    )
    return uc, replier, claude, sharer, ledger, projects


async def test_空白消息直接忽略_不触达任何端口():
    uc, replier, claude, sharer, ledger, _p = make_use_case()
    assert await uc.execute(make_msg("   \n ")) == "skipped"
    assert replier.replies == []
    assert getattr(claude, "prompts", []) == []
    assert sharer.shared == []
    assert ledger.inbound == [] and ledger.outbound == []


async def test_正常短答案_先回思考中再回正文_并记双向流水():
    uc, replier, _claude, _, ledger, _p = make_use_case()
    assert await uc.execute(make_msg()) == "replied"
    assert replier.typing_count == 1
    assert replier.replies == ["🤔 思考中…", "答案"]
    assert len(ledger.inbound) == 1 and ledger.inbound[0].sender == "wxid_test"
    assert ledger.annotations == [(1, 1, 1)]  # 入站回填:项目 1 的会话 1
    ack = ledger.outbound[0]  # 开工回执先落一行(detail=ack,网页同见)
    assert ack["text"] == "🤔 思考中…" and ack["detail"] == "ack"
    out = ledger.outbound[1]
    assert out["in_reply_to"] == 1 and out["status"] == "sending"  # 占位,终态在 finish
    assert ledger.finished[-1][1] == "replied"  # 两段式:发送成功补 replied
    assert out["text"] == "答案"
    assert out["project_id"] == 1 and out["session_id"] == 1  # 出站维度落库


async def test_长答案_走分享链接_回复含head与URL():
    long_answer = "第一行结论\n" + "x" * 500
    uc, replier, _, _sharer, _l, _p = make_use_case(claude=FakeClaude(long_answer))
    await uc.execute(make_msg())
    assert len(replier.replies) == 2
    assert "第一行结论" in replier.replies[1]
    assert "https://oss/x" in replier.replies[1]


async def test_分享失败_截断兜底():
    long_answer = "y" * 300
    uc, replier, _, _s, _l, _p = make_use_case(
        claude=FakeClaude(long_answer), sharer=FakeSharer(url=None)
    )
    await uc.execute(make_msg())
    assert "y" * 100 in replier.replies[1]
    assert "已截断" in replier.replies[1]


async def test_claude失败_回复错误提示_出站记failed():
    uc, replier, _, _, ledger, _p = make_use_case(claude=FailingClaude())
    assert await uc.execute(make_msg()) == "failed"
    assert replier.replies[0] == "🤔 思考中…"
    assert replier.replies[1].startswith("❌")
    assert ledger.outbound[-1]["status"] == "failed"


async def test_项目会话接续_同项目复用_跨项目隔离():
    projects = FakeProjects([proj(1, name="默认"), proj(2, name="店铺")])
    sessions = FakeSessions()
    uc, _r, claude, _s, _l, _p = make_use_case(projects=projects, sessions=sessions)
    await uc.execute(make_msg("第一问"))
    assert claude.session_ids[0] is None  # 新线无锚点
    assert sessions.current_of(1).cc_session_id == "sess-1"  # 锚点已回写当前线
    await uc.execute(make_msg("第二问"))
    assert claude.session_ids[1] == "sess-1"  # 同项目接续上一条线
    await uc.execute(make_msg("#店铺 帮我回差评"))
    assert claude.session_ids[2] is None  # 新项目全新会话
    assert claude.prompts[2] == "帮我回差评"  # 项目井号已剥离
    assert claude.cwds[2] == "/w/2"  # cwd 锚定项目工作区
    assert sessions.current_of(2).cc_session_id == "sess-3"


async def test_井号分流_项目与技能包共存():
    projects = FakeProjects([proj(1, name="默认"), proj(2, name="店铺")])

    class FakePacks:
        def packs_of(self, project_id: int) -> list[SkillPack]:
            return [SkillPack(name="ecom", title="电商", alias="电商")] if project_id == 2 else []

    uc, _r, claude, _s, _l, _p = make_use_case(projects=projects)
    uc2 = ProcessMessage(
        policy=uc._policy,
        claude=claude,
        replier=FakeReplier(),
        sharer=FakeSharer(),
        ledger=FakeLedger(),
        projects=projects,
        sessions=FakeSessions(),
        packs=FakePacks(),
    )
    await uc2.execute(make_msg("#店铺 #电商 写上架文案"))
    assert claude.prompts[-1] == "写上架文案"
    assert claude.packs[-1] == ("ecom",)
    assert claude.cwds[-1] == "/w/2"


async def test_切换命令直回不调claude():
    projects = FakeProjects([proj(1, name="默认"), proj(2, name="店铺")])
    uc, replier, claude, _s, _l, _p = make_use_case(projects=projects)
    assert await uc.execute(make_msg("/切换 店铺")) == "replied"
    assert "已切到「店铺」" in replier.replies[-1]
    assert claude.prompts == []  # 命令不进 claude
    assert projects.current["wxid_test"] == 2
    await uc.execute(make_msg("接着聊"))
    assert claude.session_ids[-1] is None  # 切换后进店铺项目(新会话)


async def test_切换不存在的项目_提示现有列表():
    uc, replier, _c, _s, _l, _p = make_use_case()
    await uc.execute(make_msg("/切换 不存在"))
    assert "没有找到" in replier.replies[-1]
    assert "默认" in replier.replies[-1]


async def test_项目列表命令():
    uc, replier, _c, _s, _l, _p = make_use_case()
    await uc.execute(make_msg("/项目"))
    assert "你的项目" in replier.replies[-1]
    assert "默认" in replier.replies[-1]


async def test_新用户自动建默认项目():
    projects = FakeProjects([])  # 空库
    uc, _r, claude, _s, _l, _p = make_use_case(projects=projects)
    await uc.execute(make_msg("你好"))
    assert claude.prompts == ["你好"]
    assert projects.projects_of("wxid_test")[0].name == "默认"


class SlowClaude:
    """耗时跨多个心跳间隔的 fake。"""

    def __init__(self, delay: float) -> None:
        self.delay = delay

    async def run(
        self,
        prompt: str,
        session_id: str | None = None,
        *,
        packs: tuple[str, ...] = (),
        cwd: str | None = None,
        recorder=None,
        model: str | None = None,
        permission_mode: str | None = None,
        new_session_id: str | None = None,
        msg_uuid: str | None = None,
        approval: bool = False,
        interrupt: bool = False,
    ) -> ClaudeResult:
        await asyncio.sleep(self.delay)
        return ClaudeResult(text="慢工出细活", session_id="s1")


async def test_长任务跨心跳间隔_每间隔推一次还在干活():
    uc, replier, _c, _l, _p, _pr = make_use_case(
        policy=ReplyPolicy(max_chars=100, heartbeat_interval_sec=0.05),
        claude=SlowClaude(delay=0.13),
    )
    assert await uc.execute(make_msg()) == "replied"
    beats = [r for r in replier.replies if "还在干活" in r]
    assert len(beats) == 2
    assert replier.replies[-1] == "慢工出细活"


async def test_快任务不产生心跳():
    uc, replier, _c, _l, _p, _pr = make_use_case(
        policy=ReplyPolicy(max_chars=100, heartbeat_interval_sec=0.05)
    )
    assert await uc.execute(make_msg()) == "replied"
    assert replier.replies == ["🤔 思考中…", "答案"]


async def test_附件路径附加进prompt():
    uc, _r, claude, _s, _l, _p = make_use_case()
    msg = InboundMessage(
        sender="wxid_test",
        text="[图片] 请用 Read 工具查看我发来的附件后处理",
        context_token="c",
        attachments=("/data/uploads/a1/x.png",),
    )
    await uc.execute(msg)
    assert "/data/uploads/a1/x.png" in claude.prompts[0]
    assert "Read" in claude.prompts[0]


async def test_图文混发时用户文字保留():
    uc, _r, claude, _s, _l, _p = make_use_case()
    msg = InboundMessage(
        sender="wxid_test",
        text="这个报错怎么回事",
        context_token="c",
        attachments=("/data/uploads/a1/err.jpg",),
    )
    await uc.execute(msg)
    assert "这个报错怎么回事" in claude.prompts[0]
    assert "err.jpg" in claude.prompts[0]


async def test_带附件走视觉模型_纯文本走默认模型():
    """模型路由:消息带图片/文件 → env 视觉值;纯文本 → 不传模型(默认旗舰)。"""
    uc, _r, claude, _s, _l, _p = make_use_case()
    uc2 = ProcessMessage(
        policy=uc._policy,
        claude=claude,
        replier=FakeReplier(),
        sharer=FakeSharer(),
        ledger=FakeLedger(),
        projects=FakeProjects(),
        sessions=FakeSessions(),
        env_vision_model="glm-5.3-flash",
    )
    await uc2.execute(make_msg("纯文本问题"))
    assert claude.models[-1] is None  # 默认模型
    await uc2.execute(
        InboundMessage(
            sender="wxid_test", text="看看这张图", context_token="c",
            attachments=("/up/a.png",),
        )
    )
    assert claude.models[-1] == "glm-5.3-flash"  # 带附件 → env 视觉值(ADR-014:同按网关别名)


async def test_未配置视觉模型时不路由():
    uc, _r, claude, _s, _l, _p = make_use_case()  # 默认 env_vision_model=""
    uc_v = ProcessMessage(
        policy=uc._policy,
        claude=claude,
        replier=FakeReplier(),
        sharer=FakeSharer(),
        ledger=FakeLedger(),
        projects=FakeProjects(),
        sessions=FakeSessions(),
    )
    await uc_v.execute(
        InboundMessage(
            sender="wxid_test", text="看图", context_token="c",
            attachments=("/up/a.png",),
        )
    )
    assert claude.models[-1] is None  # 未配置,不路由


async def test_同项目第二次执行_resume的是会话cc锚点():
    sessions = FakeSessions()
    uc, _r, claude, _s, _l, _p = make_use_case(sessions=sessions)
    await uc.execute(make_msg("第一问"))
    assert claude.session_ids[0] is None  # 新会话无锚点
    assert sessions.current_of(1).cc_session_id == "sess-1"  # 执行后锚点回写
    await uc.execute(make_msg("第二问"))
    assert claude.session_ids == [None, "sess-1"]  # 同项目走同一 chat_session 锚点


async def test_会话模型覆盖透传runner():
    sessions = FakeSessions()
    models = FakeModels(ModelEntry(alias="m-fast", litellm_model="openai/m-fast"))
    uc, _r, claude, _s, _l, _p = make_use_case(sessions=sessions, models=models)
    cur = sessions.ensure_current(1)
    sessions.set_model(cur.id, "m-fast")  # 会话级覆盖
    await uc.execute(make_msg("快点回"))
    assert claude.models == ["m-fast"]  # 覆盖透传 runner,不落默认


async def test_无条目env视觉路由_单通道透传():
    sessions = FakeSessions()
    uc, _r, claude, _s, _l, _p = make_use_case(
        sessions=sessions,
        models=FakeModels(),  # 目录空:沿用 env 值(ADR-014:同样按网关别名)
        env_vision_model="glm-5.3-flash",
    )
    await uc.execute(
        InboundMessage(
            sender="wxid_test", text="看图", context_token="c",
            attachments=("/up/a.png",),
        )
    )
    assert claude.models == ["glm-5.3-flash"]  # 带附件 → env 视觉值走 model 槽
    await uc.execute(make_msg("纯文本问题"))
    assert claude.models[-1] is None  # 不带附件且无 env 默认 → None,存量零变化


async def test_升级零变化_无条目无env():
    """网关目录空 + env 双空:升级路径与旧版单槽位语义等价。

    model=None 透传(不传 --model)、首条自动建线(ensure_current)、
    第二条 resume 第一条返回的锚点,回复与流水维度照常——升级零变化。
    """
    sessions = FakeSessions()
    uc, replier, claude, _s, ledger, _p = make_use_case(
        sessions=sessions,
        models=FakeModels(),  # 目录空:网关体系未启用
    )  # env_default_model / env_vision_model 均为默认 ""
    await uc.execute(make_msg("第一问"))
    assert claude.models == [None]  # 无条目无 env → 不传 --model,旧版行为
    assert replier.replies == ["🤔 思考中…", "答案"]  # 回复正常
    anchor = sessions.current_of(1)  # 首条自动建线
    assert anchor is not None and anchor.cc_session_id == "sess-1"
    assert ledger.annotations == [(1, 1, 1)]  # 入站回填项目/会话维度
    assert ledger.outbound[-1]["session_id"] == 1
    await uc.execute(make_msg("第二问"))
    assert claude.session_ids == [None, "sess-1"]  # resume 同线锚点 = 单槽位等价
    assert claude.models == [None, None]
    assert sessions.current_of(1).id == anchor.id  # 未另开新线,始终一条


async def test_首条消息截二十字为会话标题():
    sessions = FakeSessions()
    uc, _r, _c, _s, _l, _p = make_use_case(sessions=sessions)
    prompt = "帮我调研一下微信机器人框架的稳定性与消息可靠性保障方案"
    assert len(prompt) > 20  # 串必须超 20 字,确保真截断而非原串
    await uc.execute(make_msg(prompt))
    cur = sessions.current_of(1)
    assert cur is not None
    assert cur.title == prompt[:20]  # 首条消息截 20 字为标题


# -- Plan 模式:先请示后动手 -----------------------------------------------
async def test_plan命令出方案_存待审并提示批准():
    plans = FakePlanStore()
    claude = FakeClaude(answer="方案:1.后端接口 2.前端改造 3.补单测")
    uc, replier, _c, _s, _l, _p = make_use_case(claude=claude, plans=plans)
    out = await uc.execute(make_msg("/plan 给登录加图形验证码"))
    assert out == "replied"
    assert claude.modes == ["plan"]  # 只读调研模式
    assert claude.session_ids == [None]  # 全新会话,不污染项目会话
    p = plans.active_of("wxid_test")
    assert p is not None and p.plan_text.startswith("方案")
    assert any("批准" in r for r in replier.replies)


async def test_待审方案回批准_resume执行并切回可写():
    plans = FakePlanStore()
    plans.create_pending("wxid_test", "方案X", "sess-plan-9", "/w/1")
    claude = FakeClaude(answer="干完了:3 个文件,测试全绿")
    uc, replier, _c, _s, _l, _p = make_use_case(claude=claude, plans=plans)
    out = await uc.execute(make_msg("批准"))
    assert out == "replied"
    assert claude.session_ids == ["sess-plan-9"]  # 接续 plan 会话
    assert claude.modes == ["bypassPermissions"]  # 批准后全放行干活
    assert plans.active_of("wxid_test") is None  # 已消费
    assert replier.replies[-1].startswith("干完了")


async def test_待审方案回取消_丢弃不调claude():
    plans = FakePlanStore()
    pid = plans.create_pending("wxid_test", "方案X", "sess-9", None)
    claude = FakeClaude()
    uc, replier, _c, _s, _l, _p = make_use_case(claude=claude, plans=plans)
    out = await uc.execute(make_msg("取消"))
    assert out == "replied"
    assert claude.prompts == []
    assert plans.plans[pid].status == "cancelled"
    assert any("已取消" in r for r in replier.replies)


async def test_无待审方案时批准词当普通消息():
    plans = FakePlanStore()
    claude = FakeClaude()
    uc, _r, _c, _s, _l, _p = make_use_case(claude=claude, plans=plans)
    await uc.execute(make_msg("批准"))
    assert claude.prompts == ["批准"]  # 未被劫持,走正常流程


async def test_plan无任务参数提示用法():
    claude = FakeClaude()
    uc, replier, _c, _s, _l, _p = make_use_case(claude=claude, plans=FakePlanStore())
    await uc.execute(make_msg("/plan"))
    assert claude.prompts == []
    assert any("用法" in r for r in replier.replies)


async def test_新plan顶掉旧plan():
    plans = FakePlanStore()
    plans.create_pending("wxid_test", "旧方案", "s-old", None)
    claude = FakeClaude(answer="新方案")
    uc, _r, _c, _s, _l, _p = make_use_case(claude=claude, plans=plans)
    await uc.execute(make_msg("/plan 新任务"))
    p = plans.active_of("wxid_test")
    assert p is not None and p.plan_text == "新方案"
    assert [x for x in plans.plans.values() if x.status == "pending"] == [p]


# -- 会话/模型命令 + 回数字选择 --------------------------------------------
async def test_新会话命令_建线移指针():
    sessions = FakeSessions()
    uc, replier, claude, _s, _l, _p = make_use_case(sessions=sessions)
    await uc.execute(make_msg("第一问"))  # 自动开会话 1
    await uc.execute(make_msg("/新会话"))
    assert replier.replies[-1].startswith("✅ 已开新会话 #2")
    assert sessions.current_of(1).id == 2  # 指针已移到新线
    await uc.execute(make_msg("新线里说话"))
    assert claude.session_ids[-1] is None  # 新线无 CC 锚点,不接旧线


async def test_会话命令_列表含当前标记():
    sessions = FakeSessions()
    uc, replier, _c, _s, _l, _p = make_use_case(sessions=sessions)
    await uc.execute(make_msg("第一问"))
    await uc.execute(make_msg("/新会话"))
    await uc.execute(make_msg("/会话"))
    text = replier.replies[-1]
    assert "当前项目的会话" in text
    assert "1. ●" in text  # 最新线是当前,带 ● 标记
    assert "回数字切换" in text


async def test_会话带数字直切_接续旧线锚点():
    sessions = FakeSessions()
    uc, replier, claude, _s, _l, _p = make_use_case(sessions=sessions)
    await uc.execute(make_msg("第一问"))  # 会话 1,锚点 sess-1
    await uc.execute(make_msg("/新会话"))  # 会话 2 成为当前
    await uc.execute(make_msg("/会话 2"))  # 直切回列表第 2 行(=会话 1)
    assert "已切到「第一问」" in replier.replies[-1]
    assert sessions.current_of(1).id == 1
    await uc.execute(make_msg("接着聊"))
    assert claude.session_ids[-1] == "sess-1"  # 接续旧线 CC 锚点


async def test_会话菜单回0_取消不动指针():
    sessions = FakeSessions()
    uc, replier, _c, _s, _l, _p = make_use_case(sessions=sessions)
    await uc.execute(make_msg("第一问"))
    await uc.execute(make_msg("/会话"))
    await uc.execute(make_msg("0"))
    assert replier.replies[-1] == "已取消。"
    assert sessions.current_of(1).id == 1  # 指针未动


async def test_会话空列表_提示发新会话():
    uc, replier, _c, _s, _l, _p = make_use_case()
    await uc.execute(make_msg("/会话"))
    assert "还没有会话" in replier.replies[-1]
    assert "/新会话" in replier.replies[-1]


async def test_模型菜单_回1设模型_回0跟随默认():
    sessions = FakeSessions()
    models = FakeModels(
        ModelEntry(alias="m-fast", litellm_model="openai/m-fast", remark="快"),
        ModelEntry(alias="m-big", litellm_model="openai/m-big", is_default=True),
    )
    uc, replier, claude, _s, ledger, _p = make_use_case(sessions=sessions, models=models)
    await uc.execute(make_msg("/模型"))
    menu = replier.replies[-1]
    assert "可用模型" in menu and "1. m-fast" in menu
    await uc.execute(make_msg("1"))  # 回数字消费菜单
    cur = sessions.current_of(1)
    assert cur.model_alias == "m-fast"  # 已设当前会话模型
    assert "本会话模型已切为 m-fast" in replier.replies[-1]
    assert ledger.outbound[-1]["status"] == "replied"  # 命令回复落账
    await uc.execute(make_msg("/模型"))  # 消费即清,重发菜单再回 0
    await uc.execute(make_msg("0"))  # 回 0 清除覆盖
    assert sessions.current_of(1).model_alias is None
    assert "跟随默认模型" in replier.replies[-1]
    assert claude.prompts == []  # 全程不进 Claude


async def test_模型目录空_提示去管理台配():
    uc, replier, _c, _s, _l, _p = make_use_case()  # FakeModels() 无条目
    await uc.execute(make_msg("/模型"))
    assert "管理台还没配模型" in replier.replies[-1]


async def test_纯数字无待选_透传claude不劫持():
    uc, _r, claude, _s, _l, _p = make_use_case()
    await uc.execute(make_msg("42"))
    assert claude.prompts == ["42"]  # 未被数字消费劫持,正常进 Claude


async def test_待选越界数字_不消费透传claude():
    sessions = FakeSessions()
    uc, replier, claude, _s, _l, _p = make_use_case(sessions=sessions)
    await uc.execute(make_msg("第一问"))
    await uc.execute(make_msg("/会话"))  # 菜单只有 0/1 两行
    await uc.execute(make_msg("9"))
    assert "序号超范围" not in replier.replies[-1]  # 越界不命中待选
    assert claude.prompts == ["第一问", "9"]  # 纯数字照常透传 Claude


async def test_会话菜单回数字_按菜单行切线_回0取消():
    sessions = FakeSessions()
    uc, replier, _c, _s, _l, _p = make_use_case(sessions=sessions)
    await uc.execute(make_msg("第一问"))  # 会话 1(有历史)
    await uc.execute(make_msg("/新会话"))  # 会话 2 成为当前,最新线在前
    await uc.execute(make_msg("/会话"))  # 菜单:1.●新会话(新) 2.第一问(有历史)
    await uc.execute(make_msg("1"))  # 菜单第 1 行 = 最新线(会话 2)
    assert "已切到「新会话」" in replier.replies[-1]
    assert sessions.current_of(1).id == 2  # 指针切到 list_of 第一条
    await uc.execute(make_msg("/会话"))  # 消费即清,重发菜单
    await uc.execute(make_msg("0"))
    assert replier.replies[-1] == "已取消。"
    assert sessions.current_of(1).id == 2  # 回 0 指针不动


async def test_直切后裸数字透传_不命中旧菜单():
    sessions = FakeSessions()
    uc, _r, claude, _s, _l, _p = make_use_case(sessions=sessions)
    await uc.execute(make_msg("第一问"))
    await uc.execute(make_msg("/新会话"))
    await uc.execute(make_msg("/会话"))  # 发菜单,产生 pending
    await uc.execute(make_msg("/会话 2"))  # 带参直切
    await uc.execute(make_msg("1"))  # 紧跟裸数字
    assert claude.prompts[-1] == "1"  # 旧 pending 已清,透传 CC 不劫持


class NoSessionClaude(FakeClaude):
    """CC 未回会话锚点(极端:输出解析失败)——标签不得凭空造。"""

    async def run(self, prompt, session_id=None, *, recorder=None, **kw):
        r = await super().run(prompt, session_id, **kw)
        from application.ports import ClaudeResult
        return ClaudeResult(text=r.text, session_id=None)


async def test_回复带session标签_完整id可直接resume():
    """档案尾两行(99e590a):📎 机器锚点 + 🏷 项目·起止时刻;时刻不定值断前缀。"""
    uc, replier, _c, _s, ledger, _p = make_use_case(session_tag=True)
    assert await uc.execute(make_msg()) == "replied"
    assert replier.replies[-1].startswith("答案\n\n📎 sess-1\n🏷 默认 · ⏱ ")
    assert ledger.outbound[-1]["text"] == replier.replies[-1]  # 审计即所发


async def test_长文走分享链接_标签附在末尾():
    uc, replier, _c, _s, _l, _p = make_use_case(
        policy=ReplyPolicy(max_chars=5, head_chars=2), session_tag=True)
    await uc.execute(make_msg())
    assert "\n\n📎 sess-1\n🏷 默认 · ⏱ " in replier.replies[-1]  # 档案尾含标签行


async def test_无session锚点不带标签():
    uc, replier, _c, _s, _l, _p = make_use_case(
        session_tag=True, claude=NoSessionClaude())
    await uc.execute(make_msg())
    assert replier.replies[-1] == "答案"


async def test_微信链锚prompt生成msg_uuid_runner同值():
    """P0 S1:主路径落 prompt 事件时生成 uuid4 并传给 runner——
    事件列与 stdin 随行的是同一个值,result 回显才能对上账。"""
    from uuid import UUID

    class _Events:
        """最小事件仓:只录 append 明细(主路径只消费 recorder_for)。"""

        def __init__(self) -> None:
            self.appends: list[dict] = []

        def recorder_for(self, session_id: int):
            store = self

            class _R:
                def begin(self) -> int:
                    return 1

                def append(self, *, kind: str, **kw) -> None:
                    store.appends.append(dict(kind=kind, **kw))

                def bind_outbound(self, outbound_id: int) -> None:
                    pass

            return _R()

    te = _Events()
    uc, _replier, claude, _sh, _l, _p = make_use_case(turn_events=te)
    assert await uc.execute(make_msg("对账用")) == "replied"
    mu = claude.msg_uuids[-1]
    assert mu and UUID(mu).version == 4  # 每条消息现生成,不是常量哨兵
    prompts = [a for a in te.appends if a["kind"] == "prompt"]
    assert len(prompts) == 1 and prompts[0]["msg_uuid"] == mu


async def test_标签开关关_回复保持原样():
    uc, replier, _c, _s, _l, _p = make_use_case(session_tag=False)
    await uc.execute(make_msg())
    assert replier.replies[-1] == "答案"


async def test_点名技能_回复带技能播报_常驻不带():
    """WorkBuddy 式技能播报:主动点名的包在回复尾行露出;常驻包不播(噪音)。"""
    uc, replier, claude, _s, _l, _p = make_use_case()
    from domain.skill_router import SkillPack

    for always, expect in ((False, "🧩 技能:pptx"), (True, None)):
        packs = FakeSkillPacks(SkillPack(name="pptx", title="PPT",
                                         alias="ppt", always_on=always))
        uc2 = ProcessMessage(
            policy=uc._policy, claude=claude, replier=replier,
            sharer=FakeSharer(), ledger=FakeLedger(),
            projects=FakeProjects(), sessions=FakeSessions(), packs=packs,
        )
        await uc2.execute(make_msg("#ppt 做个西游介绍"))
        last = replier.replies[-1]
        if expect:
            assert expect in last, f"常驻={always} 应播报"
        else:
            assert "🧩" not in last, f"常驻={always} 不应播报"


class FakeSkillPacks:
    def __init__(self, *packs) -> None:
        self._packs = list(packs)

    def packs_of(self, project_id: int) -> list:
        return self._packs


async def test_compact命令_当前线触发compact():
    sessions = FakeSessions()
    uc, replier, claude, _s, _l, _p = make_use_case(sessions=sessions)
    await uc.execute(make_msg("第一问"))  # 自动开会话 1
    sessions.save_cc_session(1, "cc-1")
    await uc.execute(make_msg("/compact"))
    assert claude.compacts == [("cc-1", "/w/1", None)]  # 锚点/工作区/模型(空目录无 env)
    assert "已压缩" in replier.replies[-1]
    assert claude.prompts == ["第一问"]  # 斜杠没进 CC 正文


async def test_compact模型_会话已选用该别名():
    """ADR-014 D1:compact 的模型 = 该会话普通轮同款解析(会话已选优先)。"""
    sessions = FakeSessions()
    models = FakeModels(ModelEntry(alias="m-default", litellm_model="openai/m",
                                    is_default=True),
                        ModelEntry(alias="m-fast", litellm_model="openai/f"))
    uc, _r, claude, _s, _l, _p = make_use_case(
        sessions=sessions, models=models)
    await uc.execute(make_msg("第一问"))
    sessions.save_cc_session(1, "cc-1")
    sessions.set_model(1, "m-fast")  # 会话手选
    await uc.execute(make_msg("/compact"))
    assert claude.compacts[-1][2] == "m-fast"  # compact 带会话已选别名
    assert len(claude.prompts) == 1  # 斜杠命令不产生普通轮


async def test_compact模型_未选走目录默认():
    """未选会话模型:compact 解析走目录默认(与普通轮一致)。"""
    sessions = FakeSessions()
    models = FakeModels(ModelEntry(alias="m-default", litellm_model="openai/m",
                                    is_default=True))
    uc, _r, claude, _s, _l, _p = make_use_case(
        sessions=sessions, models=models)
    await uc.execute(make_msg("第一问"))
    sessions.save_cc_session(1, "cc-1")
    await uc.execute(make_msg("/compact"))
    assert claude.compacts[-1][2] == "m-default"


async def test_compact命令_新线无需压缩():
    sessions = FakeSessions()
    uc, replier, claude, _s, _l, _p = make_use_case(sessions=sessions)
    await uc.execute(make_msg("/compact"))
    assert "无需压缩" in replier.replies[-1]
    assert claude.compacts == []


async def test_compact命令_失败回执可读():
    sessions = FakeSessions()
    uc, replier, claude, _s, _l, _p = make_use_case(sessions=sessions)
    await uc.execute(make_msg("第一问"))
    sessions.save_cc_session(1, "cc-1")
    claude.compact_error = ClaudeExecutionError("该会话有任务在跑,等它完成再压缩")
    await uc.execute(make_msg("/compact"))
    assert "压缩失败" in replier.replies[-1]


async def test_改名命令_当前线改名():
    sessions = FakeSessions()
    uc, replier, claude, _s, _l, _p = make_use_case(sessions=sessions)
    await uc.execute(make_msg("第一问"))  # 自动开会话 1
    await uc.execute(make_msg("/改名 新主题"))
    assert sessions.rows[1]["title"] == "新主题"
    assert "新主题" in replier.replies[-1]
    assert claude.prompts == ["第一问"]  # 斜杠没进 CC 正文


async def test_改名命令_无参数给用法():
    sessions = FakeSessions()
    uc, replier, claude, _s, _l, _p = make_use_case(sessions=sessions)
    await uc.execute(make_msg("/改名"))
    assert "用法" in replier.replies[-1]
    assert claude.prompts == []


async def test_改名命令_无会话给提示():
    sessions = FakeSessions()
    uc, replier, _c, _s, _l, _p = make_use_case(sessions=sessions)
    await uc.execute(make_msg("/改名 新名字"))
    assert "还没有会话" in replier.replies[-1]
    assert sessions.rows == {}  # 不为改名建空线


# -- /rewind:菜单式与带参回滚 -----------------------------------------------

class _Ev:
    """turn_event 极简替身:菜单与裁剪只认 session_id/turn_no/kind/text。"""

    def __init__(self, sid: int, turn_no: int, kind: str, text: str) -> None:
        self.session_id, self.turn_no, self.kind, self.text = sid, turn_no, kind, text


class FakeTurnEvents:
    """TurnEventStore 子面 fake:events_of / trim_from / append。"""

    def __init__(self, events=()) -> None:
        self._events = list(events)
        self.trimmed: list[tuple[int, int]] = []  # (session_id, turn_no)
        self.appended: list[tuple[int, int, str]] = []

    def events_of(self, session_id: int, *, before_seq=None, limit: int = 200):
        return [e for e in self._events if e.session_id == session_id][:limit]

    def trim_from(self, session_id: int, turn_no: int) -> int:
        self.trimmed.append((session_id, turn_no))
        gone = [e for e in self._events
                if e.session_id == session_id and e.turn_no >= turn_no]
        self._events = [e for e in self._events
                        if not (e.session_id == session_id and e.turn_no >= turn_no)]
        return len(gone)

    def append(self, session_id: int, turn_no: int, *, kind: str, **kw) -> None:
        self.appended.append((session_id, turn_no, kind))

    def recorder_for(self, session_id: int):
        store = self

        class _R:
            def begin(self) -> int:
                return 1

            def append(self, *, kind: str, **kw) -> None:
                store.appended.append((session_id, 0, kind))

            def bind_outbound(self, outbound_id: int) -> None:
                pass

        return _R()


class _TranscriptPath:
    """转录路径替身:存在即可(定位真伪由 rewind 服务测试负责)。"""

    def exists(self) -> bool:
        return True


class FakeTranscript:
    """transcript 模块替身(鸭子类型):定位/计数/取原文/截断四函数。"""

    def __init__(self, total: int, lines: list[str] | None = None) -> None:
        self.total = total
        self.lines = list(lines or [])  # 第 i 个真人类行的原文(1 基)
        self.truncated: list[int] = []

    def transcript_path(self, cwd, session_id):
        return _TranscriptPath()

    def count_user_turns(self, path) -> int:
        return self.total

    def nth_user_text(self, path, n) -> str:
        return self.lines[n - 1] if 1 <= n <= len(self.lines) else ""

    def find_user_by_text(self, path, anchor) -> int:
        key = "".join(anchor.split())[:24]
        if not key:
            return 0
        hit = 0
        for i, line in enumerate(self.lines, 1):
            if key in "".join(line.split()):
                hit = i
        return hit

    def truncate_before_nth_user(self, path, n) -> None:
        self.truncated.append(n)


def _rewind_env(texts=("第一问", "第二问", "第三问"), *, lines=None):
    """rewind 用例搭法:当前线 + cc 锚点 + 三轮 prompt 事件 + 转录替身。

    默认转录原文与事件文本同源(无错位);lines 可注入错位原文。
    """
    sessions = FakeSessions()
    sessions.ensure_current(1)
    sessions.save_cc_session(1, "cc-1")
    events = [_Ev(1, i + 1, "prompt", t) for i, t in enumerate(texts)]
    te = FakeTurnEvents(events)
    tr = FakeTranscript(
        total=len(texts), lines=lines if lines is not None else list(texts))
    uc, replier, claude, _s, _l, _p = make_use_case(
        sessions=sessions, turn_events=te, rewind_transcript=tr)
    return uc, replier, claude, sessions, te, tr


async def test_rewind带参_直达回滚_斜杠不进CC():
    uc, replier, claude, _s, te, tr = _rewind_env()
    out = await uc.execute(make_msg("/rewind 2"))
    assert out == "replied"
    assert "已回滚" in replier.replies[-1]
    assert tr.truncated == [2]  # 转录截到第 2 条之前
    assert te.trimmed == [(1, 2)]  # 事件流同步裁剪
    assert (1, 2, "rewind") in te.appended  # 回滚分隔事件
    assert claude.prompts == []  # 斜杠命令不进 CC 正文


async def test_rewind无参_出菜单_序号为真实轮号_倒序展示():
    uc, replier, claude, _s, te, tr = _rewind_env()
    out = await uc.execute(make_msg("/rewind"))
    assert out == "replied"
    menu = replier.replies[-1]
    assert "3. 第三问" in menu and "1. 第一问" in menu  # 倒序,数字=轮号
    assert "回复数字" in menu
    assert te.trimmed == [] and tr.truncated == []  # 出菜单不动任何数据
    assert claude.prompts == []


async def test_rewind菜单回轮号_命中即执行():
    uc, replier, claude, _s, te, tr = _rewind_env()
    await uc.execute(make_msg("/rewind"))
    await uc.execute(make_msg("2"))  # 纯数字消费:回滚到轮号 2 之前
    assert "已回滚" in replier.replies[-1]
    assert tr.truncated == [2] and te.trimmed == [(1, 2)]
    assert claude.prompts == []


async def test_rewind菜单回0_取消不动数据():
    uc, replier, _c, _s, te, tr = _rewind_env()
    await uc.execute(make_msg("/rewind"))
    await uc.execute(make_msg("0"))
    assert replier.replies[-1] == "已取消。"
    assert te.trimmed == [] and tr.truncated == []


async def test_rewind菜单外数字_不劫持透传CC():
    uc, _replier, claude, _s, _te, _t = _rewind_env(
        texts=("一问", "二问", "三问", "四问", "五问", "六问", "七问"))
    # 七轮只显最近 5 条(菜单号 3~7):回 1(不在菜单)应放行 CC,不误吞
    await uc.execute(make_msg("/rewind"))
    await uc.execute(make_msg("1"))
    assert claude.prompts[-1] == "1"


async def test_rewind_线还没开过轮_给提示():
    uc, replier, claude, _s, _te, _tr = _rewind_env()
    uc._sessions.clear_all()
    await uc.execute(make_msg("/rewind 1"))
    assert "还没开过轮" in replier.replies[-1]
    assert claude.prompts == []


async def test_rewind_轮号越界_错误可读():
    uc, replier, _c, _s, _te, _tr = _rewind_env()
    await uc.execute(make_msg("/rewind 9"))
    assert "回滚失败" in replier.replies[-1]


async def test_rewind_任务进行中_拒绝回滚():
    uc, replier, claude, _s, te, tr = _rewind_env()
    claude.busy = True
    await uc.execute(make_msg("/rewind 1"))
    assert "任务进行中" in replier.replies[-1]
    assert te.trimmed == [] and tr.truncated == []


async def test_rewind_失败轮错位_文本锚定拒绝():
    """事件轮号与转录错位(失败轮):菜单选中的文本在转录第 n 行找不到 → 拒截。"""
    uc, replier, claude, _s, te, tr = _rewind_env(
        lines=("第一问", "被失败轮挤掉的原文", "第三问"))
    await uc.execute(make_msg("/rewind"))
    await uc.execute(make_msg("2"))  # 菜单号 2 = 事件「第二问」,转录第 2 行却不是它
    assert "找不到" in replier.replies[-1]
    assert tr.truncated == [] and te.trimmed == []  # 错位拒截,数据不动
    assert claude.closed == []  # 只读校验在前,连停笔都不发生


async def test_rewind_expect文本传递_菜单与带参同源():
    """expect_text 由该轮 prompt 事件文本派生:带参与菜单两路都带锚。"""
    uc, replier, _claude, _s, _te, _tr = _rewind_env()
    await uc.execute(make_msg("/rewind 3"))  # 带参:事件文本「第三问」在转录第 3 行
    assert "已回滚" in replier.replies[-1]
    await uc.execute(make_msg("/rewind"))  # 再出菜单(事件已被裁到剩 1、2 轮)
    await uc.execute(make_msg("1"))
    assert "已回滚" in replier.replies[-1]  # 菜单路同样锚定命中


async def test_改名命令_超长截断64():
    sessions = FakeSessions()
    uc, _replier, _c, _s, _l, _p = make_use_case(sessions=sessions)
    await uc.execute(make_msg("第一问"))
    await uc.execute(make_msg("/改名 " + "长" * 70))
    assert len(sessions.rows[1]["title"]) == 64


# ---- ADR-007:首轮平台派 id,锚点先行 ------------------------------------
class SidClaude(FakeClaude):
    """supports_session_id=True;记录 new_session_id 透传。"""

    supports_session_id = True

    async def run(self, prompt, session_id=None, **kw):
        self.kw_list = [*getattr(self, "kw_list", []), kw]
        extra = {k: v for k, v in kw.items() if k != "new_session_id"}
        result = await super().run(prompt, session_id, **extra)
        # 模拟 CC 真实行为:首建回显同 id(--session-id 语义)
        if kw.get("new_session_id"):
            result = ClaudeResult(text=result.text,
                                  session_id=kw["new_session_id"])
        return result


async def test_首轮平台派id_锚点先行_origin_platform():
    uc, _replier, claude, _sh, _ld, _p = make_use_case(
        claude=SidClaude(),
        transcript_exists=lambda cwd, s: False)
    sessions = uc._sessions
    assert await uc.execute(make_msg("新任务")) == "replied"
    kw = claude.kw_list[0]
    sid = kw["new_session_id"]
    assert sid and kw.get("session_id") is None
    # 锚点先行:spawn 前会话行已带平台派 id,origin=platform
    row = sessions.rows[sessions.pointer[1]]
    assert row["cc"] == sid
    # 先锚记录 origin=platform(尾部 result 回写是同 id 的普通覆盖,origin 不动)
    assert any(x["origin"] == "platform" for x in sessions.saved)


async def test_runner不支持或未注入_零变化():
    uc, _r, claude, _s, _l, _p = make_use_case()  # FakeClaude 无 supports 属性
    assert await uc.execute(make_msg("普通")) == "replied"
    assert claude.session_ids[0] is None  # CC 自产老路径
    row = uc._sessions.rows[1]
    assert row["cc"].startswith("sess-")  # result 回写,存量语义


async def test_派生三连撞_落回CC自产():
    uc, _r, claude, _s, _l, _p = make_use_case(
        claude=SidClaude(),
        transcript_exists=lambda cwd, s: True)  # 恒"撞"
    assert await uc.execute(make_msg("撞撞撞")) == "replied"
    assert claude.kw_list[0].get("new_session_id") is None
    row = uc._sessions.rows[1]
    assert row["cc"].startswith("sess-")  # 落回 result 回写


async def test_急停终止回温和文案_不包错误号():
    """用户点停止钮触发的强杀是动作不是故障:⏹ 文案直用,不再「❌ 信号N」。"""
    from application.ports import ClaudeFatalError

    class StopClaude(FakeClaude):
        async def run(self, *a, **k):
            raise ClaudeFatalError(
                "⏹ 本轮已停止(停止按钮或服务重启)——对话历史已保存,重发任务即可继续")

    uc, replier, _claude, _s, ledger, _p = make_use_case(claude=StopClaude())
    assert await uc.execute(make_msg()) == "failed"
    stop = [t for t in replier.replies if t.startswith("⏹")]
    assert stop, replier.replies  # 温和文案送达
    assert not any("信号" in t or t.startswith("❌") for t in replier.replies)
    assert ledger.outbound[-1]["status"] == "failed"  # 轮仍如实记失败(未完成)


# ---- 会话三模式(docs/specs/2026-11-11-session-modes-design) ----------------

async def test_模式菜单_回数字切换():
    sessions = FakeSessions()
    uc, replier, claude, _sh, _l, _p = make_use_case(sessions=sessions)
    await uc.execute(make_msg("/模式"))
    menu = replier.replies[-1]
    assert "自动" in menu and "方案" in menu and "全放权" in menu
    assert "●" in menu  # 当前位标记
    await uc.execute(make_msg("2"))
    assert sessions.current_of(1).permission_mode == "plan"
    assert "方案" in replier.replies[-1]
    assert claude.prompts == []  # 全程不进 Claude


async def test_模式带参直达_全放权带警示_回1清列():
    sessions = FakeSessions()
    uc, replier, _c, _sh, _l, _p = make_use_case(sessions=sessions)
    await uc.execute(make_msg("/模式 3"))
    assert sessions.current_of(1).permission_mode == "bypass"
    assert "⚠️" in replier.replies[-1]
    await uc.execute(make_msg("/模式 1"))
    assert sessions.current_of(1).permission_mode is None  # auto 存 NULL
    assert "自动" in replier.replies[-1]


async def test_主轮按会话模式传permission_mode():
    sessions = FakeSessions()
    uc, _r, claude, _sh, _l, _p = make_use_case(sessions=sessions)
    await uc.execute(make_msg("先干一个"))
    assert claude.modes[-1] == "bypassPermissions"  # 未设模式 = auto = 热修基线
    await uc.execute(make_msg("/模式 2"))
    await uc.execute(make_msg("建个文件"))
    assert claude.modes[-1] == "plan"  # 方案线:只读调研
    await uc.execute(make_msg("/模式 1"))
    await uc.execute(make_msg("再建一个"))
    assert claude.modes[-1] == "bypassPermissions"  # 回 auto:热修基线,零变化


async def test_plan模式轮_出方案进待审_批准后全放行执行():
    plans = FakePlanStore()
    sessions = FakeSessions()
    uc, replier, claude, _sh, _l, _p = make_use_case(sessions=sessions, plans=plans)
    await uc.execute(make_msg("/模式 2"))
    await uc.execute(make_msg("建个文件"))
    plan = plans.active_of("wxid_test")
    assert plan is not None  # 方案进待审
    assert "批准" in replier.replies[-1]  # 回复带审批引导尾巴
    n_calls = len(claude.prompts)
    await uc.execute(make_msg("批准"))  # 审批词劫持(既有路径)
    assert len(claude.prompts) == n_calls + 1
    assert claude.modes[-1] == "bypassPermissions"  # 批准执行轮全放行(009e5ac)
    assert claude.session_ids[-1] == plan.session_id  # resume 出方案的同一 CC 会话


async def test_档案尾非auto带模式标():
    sessions = FakeSessions()
    uc, replier, _c, _sh, _l, _p = make_use_case(sessions=sessions, session_tag=True)
    await uc.execute(make_msg("干个活"))
    assert "📋方案" not in replier.replies[-1]  # auto 无标记
    await uc.execute(make_msg("/模式 2"))
    await uc.execute(make_msg("再干一个"))
    assert "📋方案" in replier.replies[-1]  # 非 auto 可感知


# ---- /站点 指令族(ADR-013) ----------------------------------------------

@dataclass(frozen=True, slots=True)
class FakeSite:
    """§0 契约 domain.Site 的测试替身(B 不 import A 的真实实现)。"""

    id: int
    project_id: int
    name: str
    dir: str
    cmd: str
    port: int | None
    status: str
    created_at: str = ""
    updated_at: str = ""
    last_probe_at: str = ""
    probe_ok: bool | None = None


class FakeSiteError(Exception):
    """§0 SiteError 族的测试替身(消息按用户可读口径写)。"""


class FakeSiteService:
    """SiteService fake(§0 签名):内存表 + 调用记录,给 /站点 全族用例。"""

    def __init__(self, sites: list[FakeSite] | None = None,
                 error: Exception | None = None) -> None:
        self.sites = list(sites or [])
        self.calls: list[tuple] = []
        self.error = error

    def _note(self, op: str, *args: object) -> None:
        self.calls.append((op, *args))
        if self.error is not None:
            raise self.error

    def _set_status(self, project_id: int, name: str, status: str) -> FakeSite:
        for i, s in enumerate(self.sites):
            if s.project_id == project_id and s.name == name:
                self.sites[i] = replace(s, status=status)
                return self.sites[i]
        raise FakeSiteError(f"站点「{name}」不存在,发 /站点 看列表")

    def publish(self, project_id: int, name: str, dir: str, cmd: str,
                port: int | None = None) -> FakeSite:
        self._note("publish", project_id, name, dir, cmd, port)
        s = FakeSite(id=len(self.sites) + 1, project_id=project_id, name=name,
                     dir=dir, cmd=cmd,
                     port=port if port is not None else 4700,
                     status="running", probe_ok=True)
        self.sites.append(s)
        return s

    def pause(self, project_id: int, name: str) -> FakeSite:
        self._note("pause", project_id, name)
        return self._set_status(project_id, name, "paused")

    def resume(self, project_id: int, name: str) -> FakeSite:
        self._note("resume", project_id, name)
        return self._set_status(project_id, name, "running")

    def delete(self, project_id: int, name: str) -> None:
        self._note("delete", project_id, name)
        self.sites = [s for s in self.sites
                      if not (s.project_id == project_id and s.name == name)]

    def list(self, project_id: int) -> list[FakeSite]:
        self.calls.append(("list", project_id))
        return [s for s in self.sites if s.project_id == project_id]


async def test_站点_无服务时回未装配引导文案():
    uc, replier, _c, _sh, _l, _p = make_use_case()  # site_service 缺省 None
    await uc.execute(make_msg("/站点"))
    assert replier.replies[-1].startswith("站点能力未装配")
    await uc.execute(make_msg("/站点 发布 web . node index.js"))
    assert "未装配" in replier.replies[-1]


async def test_站点发布_回执带URL且不进claude():
    svc = FakeSiteService()
    uc, replier, claude, _sh, _l, _p = make_use_case(
        site_service=svc, site_base_url="http://10.0.0.2")
    assert await uc.execute(
        make_msg('/站点 发布 web . "node index.js" 4705')) == "replied"
    assert svc.calls == [("publish", 1, "web", ".", "node index.js", 4705)]
    assert "http://10.0.0.2:4705" in replier.replies[-1]
    assert "web" in replier.replies[-1]
    assert claude.prompts == []  # 斜杠命令不进 Claude


async def test_站点发布_命令尾数字段外不误判为端口():
    svc = FakeSiteService()
    uc, _r, _c, _sh, _l, _p = make_use_case(site_service=svc)
    await uc.execute(make_msg("/站点 发布 web . python -m http.server 8080"))
    assert svc.calls == [
        ("publish", 1, "web", ".", "python -m http.server 8080", None)]


async def test_站点列表_带状态灯与配额计数():
    svc = FakeSiteService([
        FakeSite(id=1, project_id=1, name="web", dir=".",
                 cmd="node index.js", port=4701, status="running", probe_ok=True),
        FakeSite(id=2, project_id=1, name="api", dir="api",
                 cmd="python main.py", port=4702, status="paused"),
    ])
    uc, replier, _c, _sh, _l, _p = make_use_case(site_service=svc)
    await uc.execute(make_msg("/站点"))
    text = replier.replies[-1]
    assert "(2/3)" in text  # 配额可感知
    assert "web" in text and "4701" in text and "api" in text
    assert "🟢" in text and "⏸" in text  # 状态灯
    assert "探活✓" in text
    assert "发布" in text  # 用法引导


async def test_站点列表_空态带用法():
    svc = FakeSiteService()
    uc, replier, _c, _sh, _l, _p = make_use_case(site_service=svc)
    await uc.execute(make_msg("/站点"))
    assert "还没有站点" in replier.replies[-1]
    assert "发布" in replier.replies[-1]


async def test_站点暂停与恢复_同端口复活():
    svc = FakeSiteService([FakeSite(id=1, project_id=1, name="web", dir=".",
                                    cmd="node index.js", port=4701,
                                    status="running", probe_ok=True)])
    uc, replier, _c, _sh, _l, _p = make_use_case(
        site_service=svc, site_base_url="http://10.0.0.2")
    await uc.execute(make_msg("/站点 暂停 web"))
    assert svc.calls == [("pause", 1, "web")]
    assert "已暂停" in replier.replies[-1] and "4701" in replier.replies[-1]
    assert svc.sites[0].status == "paused"
    await uc.execute(make_msg("/站点 恢复 web"))
    assert svc.calls[-1] == ("resume", 1, "web")
    assert "http://10.0.0.2:4701" in replier.replies[-1]  # 同端口复活
    assert svc.sites[0].status == "running"


async def test_站点删除_全链清():
    svc = FakeSiteService([FakeSite(id=1, project_id=1, name="web", dir=".",
                                    cmd="node index.js", port=4701,
                                    status="running")])
    uc, replier, _c, _sh, _l, _p = make_use_case(site_service=svc)
    await uc.execute(make_msg("/站点 删除 web"))
    assert svc.calls == [("delete", 1, "web")]
    assert "已删除" in replier.replies[-1]
    assert svc.sites == []


async def test_站点操作失败_错误透出可读():
    svc = FakeSiteService(error=FakeSiteError("端口 4701 已被项目 2 的「api」占用"))
    uc, replier, _c, _sh, _l, _p = make_use_case(site_service=svc)
    await uc.execute(make_msg("/站点 发布 web . node index.js"))
    assert replier.replies[-1].startswith("❌")
    assert "占用" in replier.replies[-1]  # 冲突原因精确到占用者


async def test_站点操作_名字不存在报错提示():
    svc = FakeSiteService()
    uc, replier, _c, _sh, _l, _p = make_use_case(site_service=svc)
    await uc.execute(make_msg("/站点 暂停 web"))
    assert "不存在" in replier.replies[-1]


async def test_站点发布缺参数_回用法():
    svc = FakeSiteService()
    uc, replier, _c, _sh, _l, _p = make_use_case(site_service=svc)
    await uc.execute(make_msg("/站点 发布 web"))
    assert "用法" in replier.replies[-1]
    assert svc.calls == []


async def test_站点未知子命令_回帮助():
    svc = FakeSiteService()
    uc, replier, _c, _sh, _l, _p = make_use_case(site_service=svc)
    await uc.execute(make_msg("/站点 foo bar"))
    assert "用法" in replier.replies[-1]
    assert svc.calls == []


async def test_站点带参直达_作废旧数字菜单():
    svc = FakeSiteService()
    uc, _r, _c, _sh, _l, _p = make_use_case(site_service=svc)
    await uc.execute(make_msg("/站点 发布 web . node index.js"))
    picked = uc._choices.take(make_msg("2").sender, "2")
    assert picked is None  # 带参命令清掉可能悬挂的菜单,裸数字不再误吞
