"""AppState:app.state 服务定位器的类型层(12-05 类型化落地)。

背景(42-agent 审计确认项):app.state 67 个属性无类型、routes 侧 190+ 处
取用,拼错字段名只有运行时 AttributeError 才知道。本模块给出一等类型:
路由经 `state(request)` 取用,mypy 即可检查字段名与类型。

纪律:
- 字段与 main.py 组装处一一对应;新增服务必须同步这里(否则 mypy 报缺)
- Callable 字段是组装根挂的 lambda/函数,签名即契约
- 标 Any 的字段是收紧路线:后续按域补 Protocol,不阻塞当前检查
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from fastapi import Request

from application.approval_service import ApprovalService
from application.cc_version_service import CCVersionService
from application.plan_service import PlanService
from application.ports import (
    ClaudeRunner,
    MessageLedger,
    ModelProber,
    ModelStore,
    PlanStore,
    ProjectStore,
    ScriptRunner,
    SessionStore,
    TurnEventStore,
)
from application.process_message import ProcessMessage
from application.schedule_service import ScheduleService
from application.vitals import VitalsService
from config import Settings
from domain.usage import UsageAggregates, UsageRecord


# 可调用字段的签名契约(组装根挂 lambda 的真实形态)
class ReadHistory(Protocol):
    """读会话转录历史;root 指定转录根(远端项目读控制面上的转录副本),缺省读本机。"""

    def __call__(
        self, session_id: str, limit: int = ..., *, root: Path | None = None
    ) -> list[dict[str, Any]]: ...
ScanUsage = Callable[[], list[UsageRecord]]
UsageOverview = Callable[[str], UsageAggregates]  # 参数 = 序列终点(本地日)
LatestPlanFile = Callable[[str], str | None]
ReadPack = Callable[[str], Any]  # PackDetail
ReadDirCommands = Callable[[Path], list[Any]]  # PackMember 列表
RepoName = Callable[[str], str]
TranscriptExists = Callable[[str], bool]
DeleteTranscript = Callable[[str], bool]
CcDispatch = Callable[[], dict[str, str] | None]
SessionPid = Callable[[str], int | None]


@dataclass(frozen=True)
class AppState:
    """组装根挂到 app.state 的全部服务(字段名=组装处的属性名)。"""

    # ---- 核心域(精确类型) ----
    settings: Settings
    projects: ProjectStore
    sessions: SessionStore
    tenant_store: Any  # SqliteTenantStore(多租户 P0;收紧路线:入 ports)
    models: ModelStore
    claude: ClaudeRunner
    process_message: ProcessMessage
    ledger: MessageLedger
    turn_events: TurnEventStore
    approvals: ApprovalService
    plans: PlanStore
    plan_service: PlanService
    schedule: ScheduleService
    scripts: ScriptRunner
    gitops: Any  # GitOps 具体类(infrastructure/gitops.py,未入 ports)
    git_error: type[Exception]  # GitError 类(路由 except 捕获用;收紧路线:入 ports)
    gateway: Any  # LitellmGateway(收紧路线:入 ports)
    prober: ModelProber
    cc_version: CCVersionService
    terminals: Any  # TerminalManager(收紧路线:入 ports)
    vitals: VitalsService
    oss: Any  # OssAdmin
    sharer: Any  # Sharer(ADR-003 分享链)
    cred_probe: Any  # CredProbe
    contacts: Any  # 联系人目录
    skill_packs: Any  # SkillPackStore
    message_submissions: Any  # MessageSubmissionStore
    im_lanes: Any  # 池侧车道快照

    # ---- 可调用(组装根挂的函数/lambda,签名即契约) ----
    read_history: ReadHistory
    scan_usage: ScanUsage
    usage_overview: UsageOverview
    latest_plan_file: LatestPlanFile
    read_pack: ReadPack
    read_dir_commands: ReadDirCommands
    repo_name: RepoName
    transcript_exists: TranscriptExists
    delete_transcript: DeleteTranscript
    cc_dispatch: CcDispatch
    cc_session_pid: SessionPid

    # ---- 其余外围(Any 收紧路线:按域补 Protocol) ----
    bridge: Any
    sender_router: Any  # 主动出站渠道路由(微信/飞书/钉钉),/api/send 系列用
    bridge_token: Any
    build_info: Any
    cc_changelog: Any
    cc_resources: Any
    attach_mirror: Any
    langfuse: Any
    pack_browser: Any
    pw: Any
    seed_layout: Any
    site_service: Any
    skill_backup: Any
    skill_fetch: Any
    skill_last: Any
    skill_manifest: Any
    skill_plan: Any
    skill_restore: Any
    creds: Any  # 凭证配置中心(ADR-005)
    make_browser: Callable[[Path], Any]  # 按项目 cwd 现建 SafeFileBrowser
    rewind_transcript: Any  # infrastructure.transcript 模块(定位/计数/截断三函数)
    workflow_nudge: Any
    workflow_watch: Any
    write_obs_env: Any
    write_plan_dir: Any
    plan_dir_default: Any
    read_plan_dir: Any


def state(request: Request) -> AppState:
    """路由取用组装根的类型化入口:`state(request).projects`。

    starlette 的 State 是动态属性容器;组装处(main.py lifespan)按
    AppState 字段名逐个挂载,这里 cast 后即受 mypy 检查。字段缺失在
    组装侧是纪律(missing attribute 运行时才炸),新服务两处同步。
    """
    return request.app.state  # type: ignore[return-value]
