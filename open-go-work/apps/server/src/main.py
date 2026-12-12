"""组装根:构造所有实现、注入用例、拉起桥接与 worker。

本文件是唯一允许同时看见 infrastructure 与 application 的地方(依赖倒置的接线点)。
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from api.auth import admin_gate  # 鉴权原语(挂载门用)
from api.routers import im as im_router  # IM 页数据面(/api/im/*)
from api.routers import tenant as tenant_router  # 租户域(P0 多租户基座)
from api.routes import router
from application.aggregator import MessageAggregator
from application.cc_version_service import CCVersionService
from application.file_access import ThreadedFileBrowser
from application.lanes import SenderLanes
from application.plan_service import PlanService
from application.process_message import APPROVE_WORDS, CANCEL_WORDS, ProcessMessage
from application.remote_uploads import RemoteUploader
from application.schedule_service import ScheduleService
from config import Settings
from domain.execution import RemoteUnsupported
from domain.reply_policy import ReplyPolicy
from infrastructure import transcript
from infrastructure.build_info import read_git_info
from infrastructure.cc_version import NpmCCVersionManager
from infrastructure.claude_code_journal import ClaudeCodeJournalAdapter
from infrastructure.claude_runner import (
    BUILTIN_PACK_ROOT,
    PLATFORM_PACKS,
    ClaudeCliRunner,
)
from infrastructure.db import make_engine
from infrastructure.files import SafeFileBrowser
from infrastructure.gitops import GitError, GitOps, repo_name_of
from infrastructure.ilink_bridge import Bridge
from infrastructure.model_gateway import LitellmGateway
from infrastructure.model_probe import HttpProber
from infrastructure.oss_admin import OssAdmin
from infrastructure.oss_share import OssShareSharer
from infrastructure.packs import read_dir_commands, read_pack_detail
from infrastructure.platform_tools import expose_platform_tools
from infrastructure.project_layout import ProjectAssetManager
from infrastructure.repositories import (
    SqliteContactStore,
    SqliteMessageLedger,
    SqliteMessageSubmissionStore,
    SqliteModelStore,
    SqlitePlanStore,
    SqliteProjectStore,
    SqliteSessionStore,
    SqliteSkillPackStore,
    SqliteTurnEventStore,
)
from infrastructure.schedule_store import (
    SchedulerRunner,
    SqliteScheduleStore,
)
from infrastructure.schedule_store import (
    engine_for as schedule_engine,
)
from infrastructure.script_runner import SubprocessScriptRunner
from infrastructure.transcripts import delete_transcript, read_history
from infrastructure.usage import open_usage_index, scan_usage
from infrastructure.workflow_watcher import nudge as workflow_nudge
from infrastructure.workflow_watcher import watching_workflow
from modules.mcp import create_site_mcp, mcp_router  # MCP 域门面
from modules.open_workd import (  # open-workd 域门面
    AsyncsshConnector,
    BundleStore,
    EnrollJobService,
    HostKeyStore,
    HttpxTunnelUpstream,
    OpenWorkdService,
    RemoteTranscriptMirror,
    SqliteOpenWorkdStore,
    TunnelService,
    TunnelTargets,
    open_workd_router,
)
from modules.site import site_router  # site 域门面(2026-11-23 域抽取)

# T1:jsonl 双写(console→journald/容器 + data/logs/app.jsonl 按天切)
# 取代 basicConfig;Settings 两级驱动(OGW_LOG_LEVEL/LOG_FILE/RETAIN_DAYS)。
from tracectx import TraceMiddleware, setup_logging

# 审批桥固定走本进程回环 8300(与 approve_bridge.ensure_files 的默认端口同源)
DEFAULT_APPROVALS_BASE_URL = "http://127.0.0.1:8300"

setup_logging(
    level=Settings().log_level,
    log_file=(Path(Settings().db_path).parent / "logs" / "app.jsonl")
    if Settings().log_file else None,
    retain_days=Settings().log_retain_days,
)

# ADR-008 控制流谓词(组装根专属:aggregator 不内建业务词表)——斜杠指令、
# 纯数字菜单、Plan 审批词是控制信号,直通不进合并窗口,更不能被埋进拼接文本
_CONTROL_WORDS = APPROVE_WORDS | CANCEL_WORDS


def _is_control_message(m) -> bool:
    t = m.text.strip().lower()
    return t.startswith("/") or (t.isdigit() and t != "") or t in _CONTROL_WORDS



@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = Settings()
    # 平台内置命令(oss-share 等)对 CC 子进程可见:bin 前置 PATH + 服务解释器
    expose_platform_tools(os.environ, skill_python=settings.skill_python)
    engine = make_engine(f"sqlite:///{settings.db_path}")
    ledger = SqliteMessageLedger(engine)
    # 启动清扫:上次进程中途崩溃/被杀留下的 sending 占位行终态化,
    # 不清扫则流水页永远显示"发送中"(两段式落账无中途善后窗口)
    stale = ledger.fail_stale_sending()
    if stale:
        logging.getLogger(__name__).warning(
            "启动清扫 %d 条悬挂 sending 出站行(已标 failed)", stale)

    # P5 重启恢复:上一进程遗留的 Web 链提交(queued/running)全部标
    # interrupted(detail 注明重启时间)——不自动重投(重启常是发版,重投=
    # 重复执行);消息文本在事件账本可见,用户可重发。每条提交有始有终,
    # 这就是「重启不静默丢消息」。
    from domain.timeutil import now_utc, to_display

    submissions = SqliteMessageSubmissionStore(engine)
    stale_subs = submissions.interrupt_stale(
        detail=f"服务重启于 {to_display(now_utc())} 打断,消息未丢,可重发")
    if stale_subs:
        logging.getLogger(__name__).warning(
            "启动清扫 %d 条被重启打断的 Web 提交(已标 interrupted,不重投)",
            stale_subs)
    app.state.message_submissions = submissions

    # 启动补告(ADR 复盘:重启杀轮诱发重发):上一进程被重启杀掉处理的
    # 入站消息,用户端表现为"发出去没下文"——不告知会一遍遍重发,
    # 时间线堆同文看起来像"消息重复"。延后 15s 推,等 bridge 就绪。
    from domain.ledger import interrupted_prompts

    stale_in = interrupted_prompts(
        ledger.list_recent(limit=50, direction="in"), now_utc())
    contacts = SqliteContactStore(engine)
    projects = SqliteProjectStore(
        engine,
        work_root=Path(settings.db_path).parent / "work",
    )
    projects.backfill_endpoints()  # e029 之前的飞书/钉钉会话补登记所有者,才能与新会话共用项目池
    sessions = SqliteSessionStore(engine)
    models = SqliteModelStore(engine)
    skill_packs = SqliteSkillPackStore(engine)
    plans = SqlitePlanStore(engine)
    from infrastructure.attachment_mirror import AttachmentMirror
    attach_mirror = AttachmentMirror()
    app.state.attach_mirror = attach_mirror  # 预览端点同款引用
    bridge = Bridge(settings, asyncio.get_running_loop(), contacts=contacts,
                    attach_mirror=attach_mirror)
    # 启动补告的推送部分:必须在 bridge 定义之后——stale_in 非空时
    # 先行引用未定义的 bridge 会 UnboundLocalError,进程起不来。
    if stale_in:
        async def _notify_interrupted() -> None:
            await asyncio.sleep(15)
            for m in stale_in:
                with contextlib.suppress(Exception):
                    await asyncio.to_thread(
                        sender_router.send_text, m.sender,
                        f"⚠ {to_display(m.created_at, '%H:%M')} 那条消息的处理"
                        "被服务重启打断了,没有丢;需要的话请重发一次。")
        asyncio.get_running_loop().create_task(_notify_interrupted())
        logging.getLogger(__name__).info(
            "启动补告 %d 条被重启打断的入站消息", len(stale_in))
    from im_wiring import build_im

    _im = build_im(
        settings=settings, engine=engine, bridge=bridge, projects=projects, ledger=ledger)
    feishu_service, dingtalk_service = _im.feishu_service, _im.dingtalk_service
    sender_router, replier = _im.sender_router, _im.replier
    _loop = asyncio.get_running_loop()
    gateway = LitellmGateway(settings, models)
    # ADR-007 平台派 id:转录预检注入(进程派生器/消息编排共用)——
    # 必须在下方两处使用之前定义,先行引用会 UnboundLocalError 起不来
    from infrastructure.transcript import transcript_path
    _t_exists = lambda cwd, sid: Path(transcript_path(cwd, sid)).exists()  # noqa: E731

    from application.alerter import ImAlerter

    _alerter = ImAlerter(bridge, contacts, projects, sender_router)

    # 项目级站点(ADR-013):平台级端口仲裁 + systemd user 托管,声明自治在
    # 各项目 sites/site.db。构造须先于 process_message(/站点 指令依赖注入)。
    from modules.site import (
        SiteService,
        SqlitePortRegistry,
        SqliteSiteStore,
        SystemdSiteRunner,
    )
    app.state.site_service = SiteService(
        projects=projects,
        site_stores=SqliteSiteStore.for_project,
        registry=SqlitePortRegistry(engine),
        runner=SystemdSiteRunner(),
        alerter=_alerter,
    )
    open_workd_store = SqliteOpenWorkdStore(engine)
    app.state.open_workd = OpenWorkdService(
        open_workd_store,
        stale_after_sec=settings.open_workd_stale_after_sec,
        allow_doctor_fake=settings.open_workd_allow_doctor_fake,
        pack_dirs=lambda: {name: BUILTIN_PACK_ROOT / name for name in PLATFORM_PACKS},
        tunnel=TunnelService(
            open_workd_store,
            HttpxTunnelUpstream(),
            TunnelTargets(
                gateway_base_url=lambda: (
                    settings.open_workd_tunnel_gateway_url.strip() or gateway.base_url()),
                gateway_key=gateway.api_key,
                approvals_base_url=lambda: (
                    settings.open_workd_tunnel_approvals_url.strip()
                    or DEFAULT_APPROVALS_BASE_URL),
                # bridge_token 在后面的审批装配里写入 app.state,这里延迟读取
                bridge_token=lambda: app.state.bridge_token,
            ),
        ),
    )
    open_workd: OpenWorkdService = app.state.open_workd
    # 远端项目的 CC 转录副本:历史/回退/用量/workflow 在副本上复用本机实现(派生数据,删了可重拉)
    remote_transcripts = RemoteTranscriptMirror(
        open_workd.remote.transport, settings.db_path.parent / "remote_transcripts")
    app.state.remote_transcripts = remote_transcripts

    def _workflow_watch(recorder, project_cwd: str, cc_session_id: str | None, *,
                        sharer=None, node_id: int | None = None,
                        project_id: int | None = None):
        """编排外化工厂(ADR-003):本机项目读本机产物;远端项目先同步归属机器上的产物再读,
        收尾全量同步(子代理转录一并入副本,用量据此统计),报告经 fs.* 写回项目 deliver/。"""
        if node_id is None or project_id is None or not cc_session_id:
            return watching_workflow(recorder, project_cwd, cc_session_id, sharer=sharer)
        try:
            remote = remote_transcripts.session(
                node_id=node_id, project_id=project_id, cwd=project_cwd,
                session_id=cc_session_id)
        except RemoteUnsupported:
            return contextlib.nullcontext()  # 会话 id 不是 UUID:副本无从定位,不挂

        async def refresh(final: bool) -> None:
            if final:
                await remote.sync_all()
            else:
                await remote.sync_workflow()

        return watching_workflow(
            recorder, project_cwd, cc_session_id, sharer=sharer,
            adapter=ClaudeCodeJournalAdapter(projects_root=remote_transcripts.root),
            refresh=refresh,
            report_writer=open_workd.remote.browser(node_id, project_cwd).write_text)

    def _on_node_replaced(old_node_id: int, new_node_id: int) -> None:
        projects.reassign_node(old_node_id, new_node_id)
        open_workd.transfer_tags(old_node_id, new_node_id)

    # 一键接入:SSH 只在接入时用;主机指纹记在数据目录下自己的文件里,不碰 ~/.ssh
    app.state.enroll_jobs = EnrollJobService(
        open_workd,
        AsyncsshConnector(HostKeyStore(settings.db_path.parent / "open-workd" / "known_hosts")),
        BundleStore(
            Path(settings.open_workd_dist)
            if settings.open_workd_dist
            else Path(__file__).resolve().parents[2] / "open-workd" / "dist"
        ),
        # 一键重装换了节点身份:项目的归属跟着迁到新节点
        node_replaced=_on_node_replaced,
    )
    # 远端项目(归属 open-workd 节点)的 CC 进程经节点 session.* 启动;服务器项目照旧本机子进程
    claude_runner = ClaudeCliRunner(settings, gateway=gateway, remote=open_workd.remote)

    def _machine_gate(project) -> None:
        # 派任务入口(IM / 定时任务)的归属机器闸门;服务器项目不经过
        if project.node_id is not None:
            open_workd.ensure_usable(project.node_id, write=True)

    def _project_browser(project):
        if project.node_id is None:
            return ThreadedFileBrowser(SafeFileBrowser(Path(project.cwd)))
        return open_workd.remote.browser(project.node_id, project.cwd)

    # 12-05 类型化第一步:独立构造(原先内联,组装根只能回挖私有属性)
    sharer = OssShareSharer()  # workflow 战报分享链(ADR-003)
    turn_events_store = SqliteTurnEventStore(engine)
    project_assets = ProjectAssetManager(settings.upload_root)
    process_message = ProcessMessage(
        policy=ReplyPolicy(
            max_chars=settings.max_reply_chars,
            thinking_ack=settings.thinking_ack,
            heartbeat_interval_sec=settings.heartbeat_interval_sec,
        ),
        claude=claude_runner,
        replier=replier,
        sharer=sharer,
        workflow_watch=_workflow_watch,  # ADR-003:编排外化工厂(防腐层注入,按归属选实现)
        remote_transcripts=remote_transcripts,  # 远端项目 /rewind:截断在归属机器上执行
        rewind_transcript=transcript,  # /rewind:定位/计数/截断三函数(app.state 同款代持)
        transcript_exists=_t_exists,  # ADR-007:平台派 id 的防撞预检
        file_sender=sender_router.send_file,  # 约定式交付推送:按会话渠道发(微信/飞书文件消息)
        ledger=ledger,
        projects=projects,
        sessions=sessions,
        models=models,
        packs=skill_packs,
        plans=plans,
        env_default_model=settings.claude_model,
        env_vision_model=settings.vision_model,
        reply_session_tag=settings.reply_session_tag,
        turn_events=turn_events_store,
        assets=project_assets,
        site_service=app.state.site_service,
        site_base_url=settings.site_base_url or "http://127.0.0.1",
        machine_gate=_machine_gate,
        remote_uploads=RemoteUploader(_project_browser, settings.upload_root),
    )
    app.state.settings = settings
    app.state.bridge = bridge
    app.state.sender_router = sender_router
    app.state.ledger = ledger
    app.state.projects = projects
    # ADR-015 项目终端:懒起 + 闲置 10 分钟回收;关停时全数收口(先于调度器)
    from infrastructure.pty_terminal import TerminalManager
    terminals = TerminalManager()
    terminals.start_sweeper()
    app.state.terminals = terminals
    app.state.sessions = sessions
    app.state.models = models
    app.state.contacts = contacts
    # 多租户 P0 基座(e020):账号/租户/成员/plan/session 仓储 + engine
    # (orgs 列表的项目计数要跨域读 project 表)
    from infrastructure.tenant_store import SqliteTenantStore
    app.state.tenant_store = SqliteTenantStore(engine)
    app.state.db_engine = engine
    app.state.skill_packs = skill_packs
    app.state.gateway = gateway
    app.state.prober = HttpProber()
    # 项目级 Langfuse 观测(可选能力):admin tRPC 客户端 + env 段写口
    # (组装根代持;未配管理账号时 probe 恒 False,API 层优雅降级)
    from infrastructure.claude_runner import write_observability_env
    from infrastructure.langfuse_admin import LangfuseAdmin
    app.state.langfuse = LangfuseAdmin(
        settings.langfuse_base_url, settings.langfuse_admin_email,
        settings.langfuse_admin_password, settings.langfuse_org_id)
    app.state.write_obs_env = write_observability_env
    # 热审批(specs/2026-10-12-hot-approval-design):桥两配置(幂等)+ 内存
    # 审批表;redact 复用 runner 的脱敏(组装根可 import infra)
    from application.approval_service import ApprovalService
    from infrastructure.claude_runner import _redact
    from modules.mcp import ensure_approval_files
    mcp_cfg, bridge_token = ensure_approval_files(
        Path.home() / ".config" / "open-go-work")
    settings.approval_mcp_config = Path(mcp_cfg)  # runner 与本表同源一配置
    from infrastructure.repositories import ApprovalLedgerStore
    app.state.approvals = ApprovalService(
        redact=_redact, window_sec=settings.approval_window_sec,
        ledger=ApprovalLedgerStore(engine))  # ADR-016 D3:决策事实底稿
    app.state.bridge_token = bridge_token
    app.state.plans = plans  # web chat 方案会话模式的待审方案落库(routes 代持)
    app.state.plan_service = PlanService(
        claude=claude_runner, plans=plans,
        approvals=app.state.approvals, transcript_exists=_t_exists,
        models=models, env_default_model=settings.claude_model)
    app.state.transcript_exists = _t_exists  # web chat 链的派 id 预检(routes 代持)
    # 项目级计划目录(CC plansDirectory 的项目设置口,组装根代持)
    from infrastructure.project_prefs import (
        GLOBAL_DEFAULT,
        read_plan_dir,
        write_plan_dir,
    )
    app.state.read_plan_dir = read_plan_dir
    app.state.write_plan_dir = write_plan_dir
    app.state.plan_dir_default = GLOBAL_DEFAULT
    from infrastructure.project_prefs import latest_plan_file
    app.state.latest_plan_file = latest_plan_file
    app.state.make_browser = SafeFileBrowser  # 按项目 cwd 现建(routes 不见 infra)
    # CC jsonl 转录:用量唯一真相(含降级直连)。2026-12-09 起走增量索引库
    # (独立文件,与主库同目录;派生数据,删了即重建),不再每次全量重读
    usage_index = open_usage_index(settings.db_path.parent / "transcript_index.db")
    # 两个根一次同步:本机转录 + 远端项目的转录副本(副本目录沿用 -work-pN 归属规则)
    usage_roots = [Path.home() / ".claude" / "projects", remote_transcripts.root]
    app.state.scan_usage = lambda: scan_usage(usage_roots, usage_index)
    # 用量页聚合(2026-12-09 二段):七条 GROUP BY 下推进索引库,记录不出库
    from infrastructure.usage import usage_overview
    app.state.usage_overview = lambda end: usage_overview(usage_roots, usage_index, end=end)
    app.state.read_pack = lambda name: read_pack_detail(
        settings.pack_root, name)  # 插件详情:manifest+技能/指令/专家
    app.state.read_dir_commands = lambda cwd: read_dir_commands(
        cwd)  # 项目工作区 .claude/commands(/ 面板短名指令)
    app.state.pack_browser = lambda name: SafeFileBrowser(
        settings.pack_root / name)  # 插件文件:全套浏览编辑(白名单在路由)
    _gitops = GitOps()
    app.state.gitops = _gitops  # 人类 git 操作(导入/状态/提交/同步)
    app.state.git_error = GitError  # 类也挂上:routes 精确捕获且不见 infra
    # 远端项目的 git:同一 GitOps 逻辑,命令经节点 git.run(白名单子命令)执行
    app.state.remote_gitops = lambda node_id: GitOps(
        runner=open_workd.remote.git_runner(node_id))
    app.state.repo_name = repo_name_of  # 远端地址 → 缺省项目名
    app.state.process_message = process_message
    app.state.claude = claude_runner  # web 对话端点直接复用同一 runner
    # 最近一次 CC 调度快照(argv/env 脱敏/prompt):「复制调度全貌」数据源
    app.state.cc_dispatch = claude_runner.last_dispatch
    app.state.cc_session_pid = claude_runner.session_pid
    from infrastructure import cc_resources
    app.state.cc_resources = cc_resources
    from infrastructure import cc_changelog
    app.state.cc_changelog = cc_changelog  # CC 更新解读:抓取/抽取/网关解读三件套
    app.state.sharer = sharer  # workflow 战报分享链(ADR-003)
    app.state.workflow_watch = _workflow_watch  # 编排外化工厂(ADR-003,按归属选实现)
    app.state.workflow_nudge = workflow_nudge  # hook 唤醒入口(ADR-003 二期)
    # 幂等播种入口(ADR-002 D4 消息路径触发):web 链此前漏 seed——
    # 存量项目永远补不上 hooks 注入与新布局
    app.state.seed_layout = (
        project_assets.seed_layout if project_assets else None)
    # 模板管理(ProjectAssets 协议):项目模板三端点与本地刷新走这里
    app.state.project_assets = project_assets

    # 定时任务:库真源 + APScheduler 随服务起停;执行走同一 ClaudeRunner
    schedule_store = SqliteScheduleStore(
        schedule_engine(Path(settings.db_path).parent / "schedule.db")
    )

    scripts = SubprocessScriptRunner(settings.scripts_root)
    schedule = ScheduleService(
        schedule_store, SchedulerRunner(),
        claude=claude_runner, alerter=_alerter,
        scripts=scripts,
        models=models, env_default_model=settings.claude_model,
        projects=projects, machine_gate=_machine_gate,
    )
    app.state.schedule = schedule
    app.state.scripts = scripts
    app.state.turn_events = turn_events_store
    app.state.cc_version = CCVersionService(NpmCCVersionManager())
    from application.pw_service import PwService
    from infrastructure.pw_manager import PwManager
    app.state.pw = PwService(PwManager(python=settings.skill_python))
    import infrastructure.cred_store as _cs
    from infrastructure.cred_probe import probe as _probe
    app.state.creds = _cs  # 凭证配置中心(ADR-005):api 层经组装根取用
    app.state.cred_probe = _probe
    import infrastructure.skill_backup as _sb
    app.state.skill_last = _sb.last_backup
    app.state.skill_backup = _sb.backup
    app.state.skill_manifest = _sb.build_manifest
    app.state.skill_fetch = _sb.fetch_backup
    app.state.skill_plan = _sb.restore_plan
    app.state.skill_restore = _sb.restore_selected
    from application.vitals import VitalsService
    from infrastructure.cred_probe import probe as _cp
    app.state.vitals = VitalsService(oss_probe=_cp)
    app.state.build_info = read_git_info(str(Path(__file__).resolve().parents[3]))
    app.state.oss = OssAdmin()
    app.state.read_history = read_history  # web 历史端点读 CC 转录(组装根代持)
    app.state.delete_transcript = delete_transcript  # 删除线的转录物理清理(同款代持)
    app.state.rewind_transcript = transcript  # rewind 端点:定位/计数/截断三函数(同款代持)

    async def worker() -> None:
        async def run(m) -> None:
            outcome = await process_message.execute(m)
            if outcome != "skipped":
                bridge.stats[outcome] += 1

        # 分道:同 sender FIFO 串行(防 CC resume 同会话分叉),跨 sender 并发;
        # 忙时新消息立即回执——长任务期间不再石沉大海(2026-09-23 夜 7 in 0 out)
        lanes = SenderLanes(
            emit=run, ack=replier.reply,
            busy_text=settings.busy_ack_text,
            queue_max=settings.lane_queue_max,
            full_text=settings.lane_full_text,
        )
        # IM 任务在途快照挂 state:/api/im-busy 的数据口(网页 busy 与
        # 停止钮联动——微信链路任务在前端不可见,只能问服务端)
        app.state.im_lanes = lanes

        async def emit(m) -> None:
            lanes.submit(m)  # 薄包装:aggregator 的 emit 是 async 签名

        aggregator = MessageAggregator(
            emit=emit,
            ack=replier.reply,
            window_sec=settings.aggregate_window_sec,
            max_messages=settings.aggregate_max_messages,
            is_control=_is_control_message,  # ADR-008:控制流直通,词表归组装根
            ack_text=settings.aggregate_ack_text,
        )
        while True:
            msg = await bridge.queue.get()
            await aggregator.feed(msg)

    task = asyncio.create_task(worker())
    # ADR-014:网关按 gateway_mode 启动——external 只做 /health/liveliness
    # probe(3 次退避,不起子进程),失败置 failed 由 CC 链路快速失败;
    # local(默认)无启用模型条目则零变化直落 off;bridge 起来前网关先就位。
    # 状态口:/api/models 与 /api/gateway/* 的 GatewayStatus.state 字段。
    await gateway.start()
    bridge.boot()
    app.state.feishu = feishu_service
    app.state.dingtalk = dingtalk_service
    # 有绑定则拉起长连接(不阻塞启动)
    app.state.feishu_boot = asyncio.create_task(feishu_service.start_if_bound())
    app.state.dingtalk_boot = asyncio.create_task(dingtalk_service.start_if_bound())
    app.state.site_service.start_probe_timer()  # ADR-013:站点探活 60s 循环
    schedule.start()  # 定时任务随服务常驻
    # CC 长驻池(ADR-004 D4):后台清扫空闲会话;开关关时 no-op
    _claude_runner = claude_runner
    if hasattr(_claude_runner, "start_sweeper"):
        _claude_runner.start_sweeper()
    # 启动自动迁移(2026-10-17 事故教训:代码带新列而库停在旧版,turn_event
    # 全链炸、turns 视图空)。schema 漂移必须在启动口暴露,不许带病运行。
    # 分支:老库(有 alembic_version)跑增量;新库走 stamp——迁移链只管
    # 增量列、从不建全量表(表由上面各 Store 的 create_all 出最新版),
    # 空库重放增量会撞 no such table。
    import sqlalchemy as sa
    from alembic import command
    from alembic.config import Config

    from infrastructure.migration_guard import repair_renumbered_chain
    _root = Path(__file__).resolve().parents[1]
    _cfg = Config(str(_root / "alembic.ini"))
    _cfg.set_main_option("script_location", str(_root / "migrations"))
    if sa.inspect(engine).has_table("alembic_version"):
        # 迁移编号顺延(合并云端主干)后,按旧编号跑过的库先戳回分叉点再重放
        repair_renumbered_chain(engine, _cfg)
        command.upgrade(_cfg, "head")
    else:
        command.stamp(_cfg, "head")

    # 评审 #8b:启动清过期登录会话行(登录低频,量级无害)。必须在迁移之后:
    # user_session 由 e020 迁移创建,低于 e020 的老库在迁移前查它会直接启动失败
    purged = app.state.tenant_store.purge_expired_sessions()
    if purged:
        logging.getLogger(__name__).info("清扫 %d 条过期登录会话", purged)

    try:
        yield
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        # 长驻池优雅收口(ADR-004 D4):与 graceful-shutdown 120s 配合,
        # 在途轮有排干窗口;非致命回收,被打断轮由调用方降级自愈
        _close_pool = getattr(_claude_runner, "close_pool", None)
        if _close_pool is not None:
            with contextlib.suppress(Exception):
                # P1-5/D1:关停走致命语义——在途轮温和报停不降级重跑,
                # 杜绝「重启时降级再起 one-shot → 孤儿 CC 进程(最长 4h)」
                await _close_pool(fatal=True)
        # P4:chat 后台轮在池收口后自然落账收尾(⏹/interrupted),给 10 秒
        # 排干窗口;仍挂着的取消——留给启动清扫标 interrupted
        _chat_turns = list(getattr(app.state, "chat_turns", None) or [])
        if _chat_turns:
            await asyncio.wait(_chat_turns, timeout=10)
            for t_ in _chat_turns:
                t_.cancel()
            await asyncio.gather(*_chat_turns, return_exceptions=True)
        # P1-5:lane/plan/oss/pw 的持引用后台任务统一取消排干,不留在途协程
        bg: list[asyncio.Task] = []
        for holder in ("im_lanes", "plan_service", "oss", "pw"):
            obj = getattr(app.state, holder, None)
            bg.extend(getattr(obj, "_tasks", []) or [])
            bg.extend(getattr(obj, "_bg", []) or [])
        for t_ in bg:
            t_.cancel()
        if bg:
            await asyncio.gather(*bg, return_exceptions=True)
        await feishu_service.shutdown()  # 飞书长连接:先断,免得收尾期还有新消息进来
        await dingtalk_service.shutdown()  # 钉钉 Stream 同理
        await terminals.shutdown()  # 项目终端:按会话杀干净,再放调度器与网关走
        schedule.shutdown()  # 调度器先于网关收尾
        await gateway.stop()


@asynccontextmanager
async def _root_lifespan(app_):
    """组合生命周期:MCP 子应用(不跑 mount 子应用 lifespan,须手动串)+ 平台主生命周期。"""
    from contextlib import AsyncExitStack

    async with AsyncExitStack() as stack:
        await stack.enter_async_context(mcp_sub.router.lifespan_context(mcp_sub))
        async with lifespan(app_):
            yield


app = FastAPI(
    title="open-go-work",
    version="0.1.0",
    lifespan=_root_lifespan,
    docs_url=None,  # 公网部署:关闭交互式 API 文档,减少攻击面
    redoc_url=None,
)

# T1:纯 ASGI trace 中间件(外带透传/自生成,响应头回写)
app.add_middleware(TraceMiddleware)
app.include_router(router)
app.include_router(mcp_router)  # MCP 域路由(/api/mcp)
app.include_router(site_router)  # site 域路由(/api/projects/*/sites、/api/port-registry)
app.include_router(open_workd_router)  # open-workd 域路由(/api/open-workd/*)
from modules.feishu import feishu_router  # noqa: E402  # 飞书 IM 域路由(/api/feishu/*)

app.include_router(feishu_router)
from modules.dingtalk import dingtalk_router  # noqa: E402  # 钉钉 IM 域路由(/api/dingtalk/*)

app.include_router(dingtalk_router)
app.include_router(im_router.router)
app.include_router(tenant_router.router)  # 租户域(/api/auth/*、/api/orgs/*、/api/plans)


@app.middleware("http")
async def cache_policy(request, call_next):
    """发版可见性:index.html 每次协商缓存(no-cache),浏览器立刻拿新 hash 的
    assets,不再出现「改了没生效要硬刷新」;带 hash 的 assets 反向长缓存(immutable)。"""
    response = await call_next(request)
    if request.url.path.startswith("/assets/"):
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    elif "text/html" in response.headers.get("content-type", ""):
        response.headers["Cache-Control"] = "no-cache"
    return response


# 前端托管(可选):apps/web 构建产物存在则由本服务静态托管,
# API 路由已注册在前,mount("/") 只兜底未命中的路径。独立部署时用 deploy/nginx.conf。
_settings = Settings()
_web_dist = _settings.web_dist or Path(__file__).resolve().parents[2] / "web" / "dist"


class _SpaStatic(StaticFiles):
    """SPA fallback(R3):深链(/chat/2/s/17)非磁盘路径,一律回
    index.html 交前端路由渲染;API 路由先注册,不受影响。

    类定义无条件置顶(测试要导入);是否挂载才看 dist 是否存在——
    CI 后端跑在不构建前端,条件块里定义会让导入炸 ImportError(实案)。
    """

    async def get_response(self, path: str, scope):
        from starlette.exceptions import HTTPException as _HE
        try:
            return await super().get_response(path, scope)
        except _HE as e:
            if e.status_code != 404:
                raise
            return await super().get_response("index.html", scope)


if _web_dist.is_dir():

    @app.middleware("http")
    async def _html_no_cache(request, call_next):
        """html 不缓存(资源带 hash 自带缓存键):改版即生效,根治
        「线上已更新、用户浏览器还跑旧 index.html」的缓存幽灵。"""
        resp = await call_next(request)
        if resp.media_type == "text/html":
            resp.headers["Cache-Control"] = "no-cache"
        return resp

    app.mount("/", _SpaStatic(directory=str(_web_dist), html=True), name="web")


# ---------------------------------------------------------------- 站点 MCP(ADR-013 控制面)
# lazy 代理:site_service 在 lifespan 内构造,MCP 工具调用期才解引用
class _LazySiteService:
    def __getattr__(self, name):
        return getattr(app.state.site_service, name)



mcp_sub = create_site_mcp(
    _LazySiteService(),
    base_url=_settings.site_base_url or "http://127.0.0.1",
).streamable_http_app()


# mount 子应用不继承平台中间件:X-Admin-Key 校验套共享原语的
# ASGI 门 api/auth.admin_gate(全仓唯一出处;2026-11-23 收敛)
app.mount("/mcp", admin_gate(mcp_sub, _settings))
