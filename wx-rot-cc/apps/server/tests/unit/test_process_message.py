"""应用层单测:ProcessMessage 用例(项目制),全部端口用 fake,零 IO。

重点验证:双向流水 + 项目会话接续(同项目复用 session,跨项目隔离)
+ 斜杠命令直回 + 井号分流(项目/技能包)。
"""
import asyncio
from dataclasses import replace

from application.ports import ClaudeExecutionError, ClaudeResult
from application.process_message import ProcessMessage
from domain.message import InboundMessage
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

    def create(self, sender: str, name: str) -> Project:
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
    """SessionStore fake:项目下多线对话 + 当前指针,内存实现(T6 再扩展)。"""

    def __init__(self) -> None:
        self.next_id = 1
        self.lines: dict[int, ChatSession] = {}
        self.current: dict[int, int] = {}  # project_id -> chat_session_id

    def list_of(self, project_id: int, limit: int = 20) -> list[ChatSession]:
        return [s for s in self.lines.values() if s.project_id == project_id][:limit]

    def get(self, session_id: int) -> ChatSession | None:
        return self.lines.get(session_id)

    def create(self, project_id: int, title: str = "") -> ChatSession:
        s = ChatSession(id=self.next_id, project_id=project_id, title=title)
        self.next_id += 1
        self.lines[s.id] = s
        return s

    def current_of(self, project_id: int) -> ChatSession | None:
        sid = self.current.get(project_id)
        return self.lines.get(sid) if sid is not None else None

    def set_current(self, project_id: int, chat_session_id: int) -> bool:
        s = self.lines.get(chat_session_id)
        if s is None or s.project_id != project_id:
            return False
        self.current[project_id] = chat_session_id
        return True

    def ensure_current(self, project_id: int, title_hint: str = "") -> ChatSession:
        cur = self.current_of(project_id)
        if cur is not None:
            return cur
        s = self.create(project_id, title_hint[:20])
        self.current[project_id] = s.id
        return s

    def save_cc_session(
        self, chat_session_id: int, cc_session_id: str, title_hint: str = ""
    ) -> None:
        s = self.lines.get(chat_session_id)
        if s is not None:
            self.lines[chat_session_id] = replace(s, cc_session_id=cc_session_id)

    def rename(self, session_id: int, title: str) -> bool:
        s = self.lines.get(session_id)
        if s is None:
            return False
        self.lines[session_id] = replace(s, title=title)
        return True

    def set_model(self, session_id: int, alias: str | None) -> bool:
        s = self.lines.get(session_id)
        if s is None:
            return False
        self.lines[session_id] = replace(s, model_alias=alias)
        return True

    def clear_all(self) -> None:
        self.lines.clear()
        self.current.clear()


class FakeClaude:
    def __init__(self, answer: str = "答案") -> None:
        self.answer = answer
        self.prompts: list[str] = []
        self.session_ids: list[str | None] = []
        self.packs: list[tuple[str, ...]] = []
        self.cwds: list[str | None] = []
        self.models: list[str | None] = []
        self.modes: list[str | None] = []

    async def run(
        self,
        prompt: str,
        session_id: str | None = None,
        *,
        packs: tuple[str, ...] = (),
        cwd: str | None = None,
        model: str | None = None,
        permission_mode: str | None = None,
    ) -> ClaudeResult:
        self.prompts.append(prompt)
        self.session_ids.append(session_id)
        self.packs.append(packs)
        self.cwds.append(cwd)
        self.models.append(model)
        self.modes.append(permission_mode)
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
        model: str | None = None,
        permission_mode: str | None = None,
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

    def record_inbound(self, msg: InboundMessage) -> int:
        self.inbound.append(msg)
        return len(self.inbound)

    def record_outbound(self, **kwargs: object) -> None:
        self.outbound.append(kwargs)

    def list_recent(self, limit: int = 20, direction: str | None = None) -> list[dict]:
        return []


def make_use_case(
    policy: ReplyPolicy | None = None,
    claude=None,
    sharer=None,
    projects: FakeProjects | None = None,
    plans: FakePlanStore | None = None,
    sessions: FakeSessions | None = None,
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
    uc = ProcessMessage(
        policy=policy or ReplyPolicy(max_chars=100, head_chars=20),
        claude=claude,
        replier=replier,
        sharer=sharer,
        ledger=ledger,
        projects=projects,
        sessions=sessions,
        plans=plans,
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
    out = ledger.outbound[0]
    assert out["in_reply_to"] == 1 and out["status"] == "replied"
    assert out["text"] == "答案"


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
    assert ledger.outbound[0]["status"] == "failed"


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
        model: str | None = None,
        permission_mode: str | None = None,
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
    """模型路由:消息带图片/文件 → vision_model;纯文本 → None(默认旗舰)。"""
    uc, _r, claude, _s, _l, _p = make_use_case()
    uc2 = ProcessMessage(
        policy=uc._policy,
        claude=claude,
        replier=FakeReplier(),
        sharer=FakeSharer(),
        ledger=FakeLedger(),
        projects=FakeProjects(),
        vision_model="glm-5.3-flash",
    )
    await uc2.execute(make_msg("纯文本问题"))
    assert claude.models[-1] is None  # 默认模型
    await uc2.execute(
        InboundMessage(
            sender="wxid_test", text="看看这张图", context_token="c",
            attachments=("/up/a.png",),
        )
    )
    assert claude.models[-1] == "glm-5.3-flash"  # 带附件 → 视觉模型


async def test_未配置视觉模型时不路由():
    uc, _r, claude, _s, _l, _p = make_use_case()  # 默认 vision_model=""
    uc_v = ProcessMessage(
        policy=uc._policy,
        claude=claude,
        replier=FakeReplier(),
        sharer=FakeSharer(),
        ledger=FakeLedger(),
        projects=FakeProjects(),
    )
    await uc_v.execute(
        InboundMessage(
            sender="wxid_test", text="看图", context_token="c",
            attachments=("/up/a.png",),
        )
    )
    assert claude.models[-1] is None  # 未配置,不路由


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
    assert claude.modes == ["acceptEdits"]  # 批准后切回可写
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
