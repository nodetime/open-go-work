"""应用层端口:外部能力的抽象,基础设施层提供实现(依赖倒置)。

application 只认识这里的 Protocol 与领域对象,不认识 claude CLI、
weixin-ilink SDK、oss-share、SQLAlchemy —— 那些都是 infrastructure 的事。
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

from domain.files import FileContent, FileEntry, FileSearchResult, GrepResult
from domain.im_endpoint import ImEndpoint
from domain.ledger import MessageDelivery, MessageRecord
from domain.message import InboundMessage
from domain.model_probe import ProbeResult
from domain.model_router import ModelEntry
from domain.plan import PlanRequest
from domain.project import Project
from domain.schedule import CronJob, CronRun
from domain.session import ChatSession
from domain.skill_router import SkillPack

# site 域三协议(SiteStore/PortRegistry/SiteRunner)已迁
# modules/site/domain/ports.py(2026-11-23 域抽取)。此处不可 re-export:
# modules.site 包 __init__ 会拉 site_service → 回环。旧消费方直接改走
# `from modules.site.domain.ports import ...`。


class ClaudeExecutionError(RuntimeError):
    """Claude 执行器失败(超时/退出码非零/找不到命令)。"""


class ClaudeTimeoutError(ClaudeExecutionError):
    """执行超时:重跑只会双倍耗时,调用方不应重试。"""


class ClaudeFatalError(ClaudeExecutionError):
    """确定性失败(空 prompt/命令缺失/行缓冲超限):与负载绑定,重试必然复现。

    与"会话过期"类失败相对——后者降级新会话重跑有意义;本类错误在
    run() 的重试分层里必须直抛,不给整轮重跑的机会。
    """


class GatewayUnavailableError(ClaudeFatalError):
    """模型网关不可用(ADR-014 D2):单通道强制下不降级直连,快速失败。

    消息中文且含网关 state 与 mode;继承 Fatal 分支——重跑必然再撞,
    修复入口在网关侧(启动网关或切回 OGW_GATEWAY_MODE=local),不在负载。
    """


@dataclass(frozen=True, slots=True)
class ClaudeResult:
    """一次 claude 执行的产出:回复文本 + 会话 id(用于后续 --resume 接续)。"""

    text: str
    session_id: str | None = None


class ScheduleStore(Protocol):
    """定时任务真源:任务 CRUD 与执行历史;调度器不是真源,装卸跟随变更。"""

    def list_jobs(self) -> list[CronJob]: ...
    def get_job(self, job_id: int) -> CronJob | None: ...
    def create_job(
        self, name: str, cron: str, prompt: str, packs: tuple[str, ...], kind: str = "prompt",
        project_id: int | None = None,
    ) -> CronJob: ...
    def set_enabled(self, job_id: int, enabled: bool) -> CronJob | None: ...
    def update_job(
        self, job_id: int, name: str, cron: str, prompt: str,
        packs: tuple[str, ...], kind: str = "prompt", project_id: int | None = None,
    ) -> CronJob | None: ...  # 编辑任务(含 prompt 二次修改)
    def delete_job(self, job_id: int) -> bool: ...
    def mark_last_run(self, job_id: int, when: datetime) -> None: ...
    def mark_next_run(self, job_id: int, when: datetime | None) -> None: ...
    def start_run(self, job_id: int) -> int: ...
    def finish_run(
        self, run_id: int, *, status: str, output: str = "", error: str = ""
    ) -> None: ...
    def runs_of(self, job_id: int, limit: int = 10) -> list[CronRun]: ...


class ScriptRunner(Protocol):
    """定时任务的零模型开销形态:受控目录内按名直跑脚本,产出文本。

    与 ClaudeRunner 互补:指令任务要理解与编排(花 token),
    运维类周期活(日报/巡检)只是确定性步骤,不该为它起模型。
    """

    def list(self) -> list[dict[str, str]]: ...
    def resolve(self, name: str) -> Path: ...
    async def run(self, name: str) -> str: ...


class ScheduleRunner(Protocol):
    """调度器:到点回调 fire(job_id);启停/装卸由装配根驱动。"""

    def bind(self, fire) -> None: ...
    def start(self) -> None: ...
    def shutdown(self) -> None: ...
    def install(self, job: CronJob) -> datetime | None: ...
    def remove(self, job_id: int | None) -> None: ...
    def next_run_of(self, job_id: int) -> datetime | None: ...


class CCVersionManager(Protocol):
    """运行时 claude CLI 的版本管理原语(npm 全局包)。

    npm 换的是磁盘文件,不影响在跑进程:升级零扰动、不重启服务,
    新版本自下一个 CC 子进程生效——失败回退因此总是可行。
    """

    def current(self) -> str: ...
    def latest(self) -> str: ...
    def versions(self, limit: int = 30) -> list[str]: ...
    def install(self, version: str) -> None: ...  # 失败抛异常


class ProjectAssets(Protocol):
    """项目资产三流(2026-10-05 定案):uploads 只读进 / deliver 只出。

    seed_layout:一级布局播种(uploads/deliver/tmp/repos/AGENTS.md,幂等);
    adopt_uploads:微信附件从暂存区搬入项目 uploads/(秒级时间戳命名,
    移动语义)。实现见 infrastructure,应用层只认本协议。
    """

    def seed_layout(self, cwd: str, name: str) -> None: ...
    def adopt_uploads(self, cwd: str, paths: Sequence[str]) -> Sequence[str]: ...
    # 模板(2026-12-11 文件化):控制面 data/templates 是真源,api 只认本协议
    def list_templates(self) -> list[str]: ...
    def read_template(self, template_id: str) -> str: ...
    def save_template(self, template_id: str, body: str) -> None: ...
    def valid_template_id(self, template_id: str) -> bool: ...
    def reseed_local(self, cwd: str, name: str, template_id: str) -> str: ...


class TurnRecorder(Protocol):
    """一轮工作的事件流落账口(ADR-001):有状态,绑定单一会话与轮次。

    begin 开轮(存储分配 turn_no 并记住上下文);runner 逐事件只调 append;
    bind_outbound 在流水占位后调一次,该轮事件挂上 outbound_id →
    message_delivery 外键闭环,零推断。
    """

    def begin(self) -> int: ...
    def append(
        self, *, kind: str, tool: str = "", text: str = "", payload: str = "",
        msg_uuid: str | None = None, absorbed_uuids: str | None = None,
    ) -> None: ...
    def bind_outbound(self, outbound_id: int) -> None: ...


class TurnEventStore(Protocol):
    """事件流仓储工厂:按会话造记录器;store 自身不被 runner 认识。"""

    def recorder_for(self, session_id: int) -> TurnRecorder: ...
    def events_of(
        self, session_id: int, *, before_seq: int | None = None, limit: int = 200
    ) -> list: ...
    def events_before(
        self, session_id: int, before_seq: int, *, from_turn_no: int, kinds: Sequence[str]
    ) -> list: ...
    def events_of_turn(self, session_id: int, turn_no: int) -> list: ...
    def begin_turn(self, session_id: int) -> int: ...
    def append(
        self, session_id: int, turn_no: int, *, kind: str, tool: str = "",
        text: str = "", payload: str = "",
        msg_uuid: str | None = None, absorbed_uuids: str | None = None,
    ) -> None: ...
    def bind_outbound(self, session_id: int, turn_no: int, outbound_id: int) -> None: ...

    def latest_turn_no(self, session_id: int) -> int | None: ...
    def quality_turns(self, days: int = 30, tz: int = 8) -> list: ...


class ClaudeRunner(Protocol):
    """无头执行一次 claude CLI,拿回回复与新会话 id。

    能力边界(调用方视角):
    - 会话接续:传 session_id 则 --resume 续同一上下文,回复里带新 id 滚动前移;
    - 技能包:packs 按 --plugin-dir 挂载,包名白名单校验,防路径穿越;
    - 工作区:cwd 锚定项目目录,不传落到全局默认工作区;
    - 模型路由:model(网关别名)> 全局默认(claude_model);安全网(D1):
      无论是否解析出模型,所有 spawn 恒绑网关(env + --settings 覆盖文件),
      网关不可用抛 GatewayUnavailableError,不降级直连;
    - 权限:permission_mode 控制 CC 的工具审批面,通常 plan/acceptEdits;
    - 热审批:supports_approval=True 的实现接受 approval=True,把 CC 的权限/
      计划/提问经审批桥递给宿主裁决(specs/2026-10-12-hot-approval-design);
    - 事件流:recorder 传入则逐事件落账(text/thinking/tool_use/tool_result),
      None=不落(脚本/心跳等无会话上下文的调用零变化)。
    """

    supports_approval: bool = False

    async def compact(
        self, session_id: str, *, cwd: str | None = None, model: str | None = None,
        node_id: int | None = None,
    ) -> ClaudeResult:
        """压缩既有会话上下文(/compact):转录浓缩为摘要,session_id 不变。

        node_id:归属机器(open-workd 节点);None = 服务器本机。

        model:调用方按该会话普通轮同款解析出的别名(漏传退全局默认,
        安全网保证仍绑网关)。实现方约定:忙线(在途轮)抛
        ClaudeExecutionError,调用方给可读回执。
        """
        ...

    async def run(
        self,
        prompt: str,
        session_id: str | None = None,
        *,
        packs: Sequence[str] = (),
        cwd: str | None = None,
        model: str | None = None,
        permission_mode: str | None = None,
        recorder: TurnRecorder | None = None,
        approval: bool = False,
        new_session_id: str | None = None,
        msg_uuid: str | None = None,
        interrupt: bool = False,
        node_id: int | None = None,
    ) -> ClaudeResult:
        """执行并等待完成;失败语义由实现兜底,调用方不重试。

        - node_id:项目归属机器;None = 服务器本机子进程,非空 = 经节点 session.*
          起 claude(控制面本机路径参数与网关 env 由节点生成,见 RemoteSessionLauncher);

        - prompt:完整提示词(附件路径等引导已在上游拼好);
        - session_id:None=新会话;带 id 失败(过期/被清理)实现方自动降级
          新会话重跑一次,语义对调用方透明;
        - packs:技能包名(非路径),非法名抛 ClaudeExecutionError;
        - model:网关别名(单次路由优先于全局默认 claude_model);网关不可用
          抛 GatewayUnavailableError 快速失败,不降级直连(ADR-014 D2);
        - permission_mode:透传 CC --permission-mode(plan/bypassPermissions);
    - new_session_id:首建时平台派生的出生证 id(ADR-007),与 session_id 互斥;
        - msg_uuid:消息级对账 id(P0):池路径随 stdin user 行顶层进 CC,
          result 的 user_message_uuids 回显由实现落 recorder;one-shot 路径
          prompt 走 argv 无法随行,留空即可(对账退回旧行为);
        - approval:挂审批桥(仅 supports_approval=True 的实现认此参);
        - interrupt(Interrupt & send):忙会话打断转向——SIGTERM 杀进程、
          排队轮偷渡、--resume 重起、本消息直写 stdin 即跑;不忙/不在池
          自然降级为普通发送。只对池路径生效;
        - 超时抛 ClaudeTimeoutError(等待即惩罚,不重试)。
        """
        ...

    def is_busy(self, cc_session_id: str) -> bool: ...
    def pool_link(self, sid: str) -> dict | None: ...
    async def resume_queue(self, cc_session_id: str) -> bool: ...


class RemoteSessionLauncher(Protocol):
    """远端 claude 进程的启动口(ClaudeCliRunner 的 ProcessLauncher 接缝之远端侧)。

    start_session 返回 asyncio.subprocess.Process 同形对象;失败抛 OSError 族,
    与本机 spawn 失败同一处理路径。claude_args 不含程序名与控制面本机路径参数。
    """

    def model_source(self, node_id: int) -> str: ...

    async def start_session(
        self, node_id: int, claude_args: list[str], cwd: str, env: dict[str, str]
    ) -> Any: ...


class ModelGateway(Protocol):
    """LLM 网关:CC 经它访问任意 provider(ADR-014 单通道);

    未运行时 runner 抛 GatewayUnavailableError 快速失败,不降级直连。
    state():off | starting | running | failed,报告给 UI 系统状态。
    """

    def state(self) -> str: ...
    def is_running(self) -> bool: ...
    def base_url(self) -> str: ...
    def api_key(self) -> str: ...


class ModelProber(Protocol):
    """上游探测:直打上游验证单条可用性 + 拉上游模型列表(不经自家网关)。"""

    async def probe(self, entry: ModelEntry) -> ProbeResult: ...

    async def fetch_models(self, base_url: str, api_key: str) -> list[str]: ...


class Replier(Protocol):
    async def typing(self, msg: InboundMessage) -> None: ...
    async def reply(self, msg: InboundMessage, text: str) -> None: ...


class Sharer(Protocol):
    """长文转公网链接;不可用返回 None(调用方截断兜底)。"""

    async def share(self, text: str) -> str | None: ...


class ConversationStore(Protocol):
    """会话接续:每个微信 sender 独立的 claude 会话。"""

    def get_session(self, sender: str) -> str | None: ...
    def save_session(self, sender: str, session_id: str) -> None: ...
    def clear(self, sender: str | None = None) -> None: ...


@dataclass(frozen=True, slots=True)
class Contact:
    """通讯录条目:sender id -> 备注名。"""

    sender: str
    display_name: str
    updated_at: str = ""


class ContactStore(Protocol):
    """微信备注 + 发送凭证:iLink 只给匿名 user_id,名字由管理台标注;
    context_token 随每条入站消息刷新落库,主动发送时取用。"""

    def get_name(self, sender: str) -> str: ...
    def set_name(self, sender: str, display_name: str) -> None: ...
    def get_token(self, sender: str) -> str: ...
    def save_token(self, sender: str, token: str) -> None: ...
    def list_all(self) -> list[Contact]: ...


class ProjectStore(Protocol):
    """项目 = 控制平面锚点:当前项目指针、归属全挂项目上;对话线见 SessionStore。"""

    def bind_endpoint(
        self, sender: str, channel: str, *, tenant_id: int | None, owner_user_id: int | None
    ) -> None:
        """登记 IM 端点的所有者:有完整所有者的端点按所有者共用项目池。"""
        ...
    def assign_unowned(self, sender: str, tenant_id: int | None, owner_user_id: int | None) -> int:
        """给该 sender 名下还没有归属的项目补租户/所有者(幂等),返回受影响行数。"""
        ...
    def current_pointers(self) -> dict[str, int]:
        """全部端点的当前项目指针 {sender: project_id},只读。"""
        ...
    def update_endpoint_profile(self, sender: str, kind: str, display_name: str) -> bool:
        """记下 IM 端点的会话类型/名称;端点不存在返回 False。"""
        ...
    def list_endpoints(self) -> list[ImEndpoint]:
        """全部已登记的 IM 端点。"""
        ...
    def latest_im_sender(self) -> str | None:
        """最近绑定的 IM 会话键,没有则 None。"""
        ...
    def backfill_endpoints(self) -> int:
        """补登记 e029 之前的 IM 会话端点(幂等),返回新登记数。"""
        ...
    def projects_of(self, sender: str) -> list[Project]: ...
    def list_all(self) -> list[Project]: ...
    def get(self, project_id: int) -> Project | None: ...
    def get_of(self, project_id: int) -> Project | None: ...
    def senders_using(self, project_id: int) -> list[str]: ...
    def clear_observability(self, project_id: int) -> bool: ...
    def ensure_default(self, sender: str) -> Project:
        """无项目则建默认并设当前;有则返回当前(失效则回退第一个)。"""
        ...
    def create(
        self,
        sender: str,
        name: str,
        *,
        node_id: int | None = None,
        cwd: str | None = None,
        slug: str | None = None,
        tenant_id: int | None = None,
        owner_user_id: int | None = None,
    ) -> Project:
        """node_id 非空时 cwd 必填(节点上的路径),不在控制面建目录。
        slug / tenant_id / owner_user_id 见多租户:归属在租户,sender 只是可选的微信回信地址。"""
        ...
    def find_by_name(self, sender: str, name: str) -> Project | None: ...
    def set_current(self, sender: str, project_id: int) -> bool: ...
    def purge(self, project_id: int, *, recycle: bool = False) -> str | None:
        """硬删项目行+目录:仅 git 导入失败回滚用(刚建的空项目无数据可保)。"""
        ...


@dataclass(frozen=True, slots=True)
class GitCommandResult:
    code: int
    stdout: str
    stderr: str


class GitCommandRunner(Protocol):
    """git 命令执行端口:本地子进程或节点 git.run;超时抛 TimeoutError。

    args 不含 `git` 与 `-C`:cwd 单独传(None = 不指定工作目录,仅本地 init 用)。
    """

    async def run(self, cwd: str | None, args: list[str], timeout: int) -> GitCommandResult: ...


class GitOpsPort(Protocol):
    """人类的 git 操作(导入/状态/差异/提交/同步/放弃)——infra 子进程实现。"""

    async def clone(self, url: str, dest: str, branch: str | None = None) -> str: ...
    async def is_repo(self, cwd: str) -> bool: ...
    async def status(self, cwd: str) -> object: ...
    async def diff(self, cwd: str, path: str | None = None) -> str: ...
    async def commit(self, cwd: str, message: str, paths: list[str] | None) -> str: ...
    async def discard(self, cwd: str, paths: list[str]) -> None: ...
    async def sync(self, cwd: str, op: str) -> str: ...


class SessionStore(Protocol):
    """会话(项目下多线):微信端经 project.current_session_id 指针消费。"""

    def list_of(self, project_id: int, limit: int = 20) -> list[ChatSession]: ...
    def get(self, session_id: int) -> ChatSession | None: ...
    def find_by_cc_session(self, cc_session_id: str) -> ChatSession | None: ...
    def create(self, project_id: int, title: str = "") -> ChatSession: ...
    def current_of(self, project_id: int) -> ChatSession | None: ...
    def projects_with_current_session(self, project_ids: Sequence[int]) -> set[int]: ...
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
    def set_permission_mode(self, session_id: int, mode: str | None) -> bool: ...
    def delete(self, session_id: int) -> bool:
        """删除会话:行+流水+轮事件级联清;当前指针指向它则置空。"""
        ...
    def clear_all(self) -> None: ...  # 换绑:作废全部会话(连行删除)


class ModelStore(Protocol):
    """模型目录:管理台 CRUD;default/vision 应用层保证至多一个启用位。"""

    def list_all(self) -> list[ModelEntry]: ...
    def get(self, model_id: int) -> ModelEntry | None: ...
    def create(self, entry: ModelEntry) -> int: ...
    def update(self, model_id: int, **fields: object) -> bool: ...
    def delete(self, model_id: int) -> bool: ...


class PlanStore(Protocol):
    """待审批方案(Plan 模式):一人同时只有一个 pending。"""

    def create_pending(
        self, sender: str, plan_text: str, session_id: str | None, cwd: str | None
    ) -> int: ...
    def active_of(self, sender: str) -> PlanRequest | None:
        """取 pending 且未过期的方案;过期方案顺手置 expired(惰性清理,免定时任务)。"""
        ...
    def get(self, plan_id: int) -> PlanRequest | None: ...
    def update_status(
        self, plan_id: int, status: str, result: str | None = None
    ) -> bool: ...
    def update_text(self, plan_id: int, plan_text: str) -> bool: ...
    def update_session(self, plan_id: int, session_id: str) -> bool: ...
    def complete(self, plan_id: int, status: str) -> None: ...


class MessageSubmissionStore(Protocol):
    """Web 链提交落库(P5):一次 /api/chat 提交一行,重启不静默丢消息。

    状态机 queued → running → settled | interrupted;失败结算也是 settled
    (detail 记原因)——每条提交都有始有终,可追溯。
    """

    def create(
        self, session_id: int, turn_no: int, msg_uuid: str | None, text: str
    ) -> int: ...
    def mark(self, sub_id: int, state: str, *, detail: str = "") -> None: ...
    def interrupt_stale(self, *, detail: str) -> int:
        """重启恢复:遗留 queued/running 批量标 interrupted;不重投。"""
        ...


class SkillPackStore(Protocol):
    """技能包目录 + 按项目的开通关系。"""

    def packs_of(self, project_id: int) -> list[SkillPack]: ...
    def pack_counts(self, project_ids: Sequence[int]) -> dict[int, int]: ...
    def grant(self, project_id: int, pack: str, *, always_on: bool = False) -> bool: ...
    def revoke(self, project_id: int, pack: str) -> bool: ...
    def upsert_pack(
        self, name: str, title: str, *, alias: str = "", keywords: Sequence[str] = ()
    ) -> None: ...
    def delete_pack(self, name: str) -> bool: ...
    def list_packs(self) -> list[SkillPack]: ...


class MessageLedger(Protocol):
    """消息流水:入站发号、出站关联、交付回执、供管理界面读取。

    交付(delivery)语义:record_outbound 先占位(sending)拿 id,
    发送出口回填 add_delivery,终态由 finish_outbound 补——两段式。
    """

    def record_inbound(self, msg: InboundMessage) -> int: ...
    def last_inbound_at(self, senders: Sequence[str]) -> dict[str, datetime]: ...
    def annotate_inbound(
        self, record_id: int, *, project_id: int, session_id: int
    ) -> None:
        """入站发号后回填归属维度(路由定位到项目/会话时调用)。"""
        ...
    def record_outbound(
        self,
        *,
        in_reply_to: int | None,
        sender: str,
        text: str,
        status: str,
        sender_name: str = "",
        duration_sec: float = 0.0,
        detail: str = "",
        project_id: int | None = None,
        session_id: int | None = None,
    ) -> int:
        """出站落账,返回新行 id(sending 占位 → 发送 → finish)。"""
        ...
    def finish_outbound(
        self, record_id: int, *, status: str, duration_sec: float = 0.0
    ) -> None:
        """补出站终态(replied/failed)与耗时(占位时未知)。"""
        ...
    def add_delivery(
        self,
        record_id: int | None,
        *,
        channel: str,
        status: str,
        detail: str = "",
        source: str = "reply",
    ) -> None:
        """IM 投递回执:发送出口程序调用(成功/失败各一行);孤儿交付 record_id 为空。"""
        ...
    def deliveries_of(
        self, record_ids: list[int]
    ) -> dict[int, list[MessageDelivery]]:
        """批量取交付回执(一条 IN 查询,消息列表聚合防 N+1)。"""
        ...
    def list_recent(
        self,
        limit: int = 50,
        direction: str | None = None,
        project_id: int | None = None,
        session_id: int | None = None,
    ) -> list[MessageRecord]: ...


class SyncFileBrowser(Protocol):
    """本机文件系统实现(SafeFileBrowser)的同步形态;路由经 ThreadedFileBrowser 异步化。"""

    def list_dir(self, rel: str) -> list[FileEntry]: ...
    def read_file(self, rel: str) -> FileContent: ...
    def search_names(self, q: str) -> FileSearchResult: ...
    def search_text(self, q: str) -> GrepResult: ...
    def write_text(self, rel: str, content: str) -> None: ...
    def save_bytes(self, rel: str, data: bytes) -> None: ...
    def exists(self, rel: str) -> bool: ...
    def mkdir(self, rel: str) -> None: ...
    def delete(self, rel: str) -> None: ...


class FileBrowser(Protocol):
    """项目工作区文件管理:红线是一切路径必须落在项目 cwd 内(越界 PermissionError)。

    异步:远端项目的实现每个调用都是一次节点往返;本机实现包一层 to_thread,
    顺带把大目录遍历挪出事件循环。
    """

    async def list_dir(self, rel: str) -> list[FileEntry]: ...
    async def read_file(self, rel: str) -> FileContent: ...
    async def search_names(self, q: str) -> FileSearchResult: ...
    async def search_text(self, q: str) -> GrepResult: ...
    async def write_text(self, rel: str, content: str) -> None: ...
    async def save_bytes(self, rel: str, data: bytes) -> None: ...
    async def exists(self, rel: str) -> bool: ...
    async def mkdir(self, rel: str) -> None: ...
    async def delete(self, rel: str) -> None: ...


# ---------------------------------------------------------------- Workflow 外化(ADR-003)

@dataclass(frozen=True)
class WorkflowEvent:
    """统一编排事件:我们自己的稳定契约,与 CC 产物格式解耦。

    kind: agent_started | agent_result;payload 存原始 JSON(保真,
    渲染层按 adapter_version 解释,不做有损转译)。
    """

    kind: str
    run_id: str
    label: str
    phase: str
    payload: str = ""
    agent_id: str = ""  # CC 子代理 id:started/result 配对键(渲染层状态归位)


class WorkflowAdapter(Protocol):
    """CC 编排产物 → WorkflowEvent(防腐层:ADR-003 D2)。

    实现必须无状态、可重入、绝不因格式不识别而抛异常——外化层的
    任何失败只降级可见性,不阻塞执行(D5 降级链)。实现见
    infrastructure/claude_code_journal.py(CC 格式只许出现在那里)。
    """

    def locate(self, project_cwd: str, cc_session_id: str | None) -> Path | None:
        """定位该 CC 会话的产物目录;找不到返回 None(常态:未跑 workflow)。"""
        ...

    def events(self, session_dir: Path, *, since: int = 0) -> tuple[list[WorkflowEvent], int]:
        """增量读编排事件(since=已消费行数),返回 (事件, 新游标)。"""
        ...

    def snapshot(self, session_dir: Path) -> dict | None:
        """运行快照(name/status/phases/agent_count);终态汇总用。"""
        ...


class Redactor(Protocol):
    """审批脱敏(str -> str):审批卡对外展示前的敏感信息遮蔽。

    实现为 infrastructure 的脱敏函数(组装根注入),ApprovalService
    只依赖此形状,不 import 实现所在层(架构红线)。
    """

    def __call__(self, text: str, /) -> str: ...


class ApprovalLedger(Protocol):
    """人机决策事实底稿(ADR-016 D3):approval_decision 表的写端口。

    内存审批表管实时(long-poll Event 唤醒);本端口把每次 AI 问人/
    人的裁决落到 SQLite 全量保留——重启不丢,迭代二「多项目统一
    决策台」直取此数据。写失败由调用方吞掉(不阻塞裁决链)。
    """

    def insert_pending(
        self, *, session_id: str, project_id: int | None, sender: str,
        kind: str, tool_name: str, input_json: str, question_text: str,
    ) -> int:
        """桥 create 即落 pending 行,返回库 id(回填用)。"""
        ...

    def mark_final(
        self, ledger_id: int, *, status: str, verdict: str,
        answer_message: str, source: str,
    ) -> None:
        """裁决/超时回填终态(web/wechat/auto_timeout/auto_plan_window)。"""
        ...


class PwRuntime(Protocol):
    """Playwright 运行时(浏览器/依赖环境管理)。

    PwService 只依赖此形状;实现 infrastructure.pw_manager.PwManager
    结构化满足即可,无需继承(架构红线:application 不 import infrastructure)。
    """

    def current(self) -> str: ...
    def lib_versions(self) -> list[str]: ...
    def browser_status(self) -> list[dict]: ...
    def get_headless(self) -> bool: ...
    def set_headless(self, v: bool) -> None: ...
    def deps_status(self) -> list[dict]: ...
    def stale_revisions(self) -> list[dict]: ...
    def uninstall_browser(self, name: str, revision: str) -> bool: ...
    async def install_lib(self, version: str = "") -> str: ...
    async def install_browser(self, browser: str, with_deps: bool) -> str: ...
    async def install_deps(self, names: list[str]) -> str: ...


# site 域三协议(SiteStore/PortRegistry/SiteRunner)已迁
# modules/site/domain/ports.py(2026-11-23 域抽取)。此处不可 re-export
# 也不留副本:modules.site 包 __init__ 会拉 site_service → 回环。
# 旧消费方直接 `from modules.site.domain.ports import ...`。
