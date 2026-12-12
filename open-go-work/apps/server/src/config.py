"""配置:环境变量前缀 OGW_,支持 .env 文件。"""
from pathlib import Path

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from modules.open_workd import HEARTBEAT_INTERVAL_SECONDS

# 低于两个心跳间隔,在线节点会在两次心跳之间被误判 stale
MIN_OPEN_WORKD_STALE_AFTER_SEC = 2 * HEARTBEAT_INTERVAL_SECONDS


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="OGW_", env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    # iLink 登录凭据(扫码成功后自动写入,重启免扫码)
    creds_file: Path = Path("data/creds.json")

    # 消息审计日志(SQLite)
    db_path: Path = Path("data/open-go-work.db")

    # 微信发来的图片/文件落盘根目录(按 sender 哈希分子目录)
    upload_root: Path = Path("data/work/uploads")

    # claude CLI 的执行目录(工作目录),建议指向你的主项目仓库
    claude_cwd: Path = Path("..")

    # 技能包根目录(--plugin-dir 白名单的锚点);包是产品资产,进 git
    pack_root: Path = Path("packs")

    # 定时脚本任务的白名单根目录(只按名引用,禁路径穿越)
    scripts_root: Path = Path("scripts")

    # trace 日志(T1):级别 / 文件双写开关(容器形态可关,stdout-only) / 保留天数
    log_level: str = "INFO"
    log_file: bool = True
    log_retain_days: int = 14

    # claude -p 单次任务超时(秒);4h:长任务放宽,期间由心跳推送安抚。
    # float:测试可用亚秒值触发超时路径
    claude_timeout: float = 14400

    # CC 长驻会话池(ADR-004):活跃会话免每轮冷启动、轮中插话排队;
    # 0 = 一键回退 one-shot 路径(回滚开关)
    cc_persistent: bool = True
    # 空闲回收 TTL(秒):无 in-flight 轮且超时未动 → SIGTERM 收进程,
    # 下次消息 --resume 无损重起(用户定调 30 分钟)
    cc_idle_ttl_sec: int = 1800
    # 池上限:每 CC 进程数百 MB 常驻,超限按最久空闲回收(内存护栏)
    cc_pool_max: int = 6

    # 热审批桥(specs/2026-10-12-hot-approval-design):--mcp-config 指向的
    # 桥挂载配置(server 启动时生成,见 infrastructure/approve_bridge.ensure_files)
    approval_mcp_config: Path = Path(
        "~/.config/open-go-work/approve-mcp.json").expanduser()
    # 审批窗口(秒):桥 long-poll 上限,窗口尽自动 deny 走两段式降级
    approval_window_sec: float = 110.0

    # 长任务心跳间隔(秒):到点未完成就给微信推"还在干活";0 = 禁用
    heartbeat_interval_sec: int = 1800

    # 消息聚合窗(ADR-008,秒):所有消息首条起固定开窗,静默超时下发;0 = 禁用直通
    aggregate_window_sec: float = 20.0
    aggregate_max_messages: int = 3  # 窗内条数上限:满即封轮,第 N+1 条起新轮

    # 聚合开窗回执文案(首条一次);{window} 替换为窗口秒数,{kind} 替换为 消息/图片/语音/文件
    aggregate_ack_text: str = (
        "✓ 收到{kind},等你说完\n({window} 秒内连发的消息会合并成一条处理)"
    )
    # 开工回执(执行层,真正调 CC 的时点):合并轮文案"收齐 N 条"在
    # process_message 内置,单条沿用 reply_policy.thinking_ack

    # 忙时回执:同 sender 上一条还在执行,新消息立即回此文案({min}=已执行分钟,不足 1 按 1);空 = 不发
    busy_ack_text: str = "⏳ 还在干上一个活({min} 分钟),这条已记录,完成即依次处理"

    # 分道队列上限(条):同联系人积压满即弃新条并回执;0 = 无界
    lane_queue_max: int = 20
    # 队满回执文案({max} = 上限);空 = 不发(不建议:退回静默丢弃)
    lane_full_text: str = "⚠️ 排队已满({max} 条),这条没接住,等消化几条再发"

    # CC 回复末尾附带原生会话锚点(📎 完整 id,可直接 --resume);关掉则不带
    reply_session_tag: bool = True

    # 站点对外地址前缀(ADR-013):发布回执/MCP 返回拼 URL 用;空 = http://127.0.0.1
    site_base_url: str = ""

    # 可选:指定模型(--model),留空用 claude 默认
    claude_model: str = ""

    # 可选:消息带图片/文件时切换的多模态模型(如 glm-5.3-flash);空=不路由
    vision_model: str = ""
    # 语音识别(可选):OpenAI 兼容的 /audio/transcriptions。配置后飞书语音优先走它,
    # 不配置则用飞书自带识别(免费版租户额度为 0,用不了)。例:
    #   OGW_STT_BASE_URL=https://api.groq.com/openai/v1  OGW_STT_MODEL=whisper-large-v3
    stt_base_url: str = ""
    stt_api_key: str = ""
    stt_model: str = "whisper-1"
    stt_language: str = "zh"

    # 智谱官方 MCP 连接器(web-search-prime/web-reader)的 API key;
    # 仅注入 CC 子进程环境变量,插件 .mcp.json 以 ${ZHIPU_API_KEY} 引用——
    # key 落 .env(git 外),packs 是 git 资产不存明文
    zhipu_api_key: str = ""

    # LiteLLM 网关监听端口(仅本机 127.0.0.1);无启用模型条目时不启动
    gateway_port: int = 4600
    # litellm 记账路径(master key/健康检查)强制要 PostgreSQL;空=不注
    # (2026-10-27 实测:升级后无 db 时 /health 与 master 路径全 no_db 400)
    gateway_db_url: str = ""

    # ADR-014 模型通道收敛:external = 外部 LiteLLM 单通道——网关不托管
    # 子进程,启动只做 /health/liveliness probe,base_url/api_key 直返
    # OGW_GATEWAY_URL/KEY;local(默认)= 本地子进程现状零变化,兼回滚开关
    gateway_mode: str = "local"  # local | external
    gateway_url: str = ""
    gateway_key: str = ""
    # external 网关的容器名:体检查状态、设置页「重启网关」用(线上与 deploy/local 同名)
    gateway_container: str = "ogw-litellm"
    # 技能脚本(one-take 等)的 python 解释器;空 = PATH 上第一个不属于本服务 venv 的 python3
    skill_python: str = ""

    # 进程托管(设置页「重启服务」):默认 systemd user unit(线上形态);
    # restart_cmd 非空 = 非 systemd 托管(本地 ./ogw 写入),脱离会话延迟执行它
    systemd_unit: str = "open-go-work"
    restart_cmd: str = ""

    # 回复超过该长度时,走 oss-share 生成链接
    max_reply_chars: int = 1800

    # 收到消息立即回执的文案(留空可禁用)
    thinking_ack: str = "🤔 思考中…"

    # 管理端点鉴权(X-Admin-Key);留空 = 不鉴权,仅建议本机/内网使用
    admin_key: str = ""

    # 管理台登录账号/密码(POST /api/auth/login 校验后发放 key)
    admin_user: str = "admin"
    admin_password: str = "admin1234"  # 种子账号(与线上一致);公网部署必须经 .env 改掉

    # Langfuse 观测(可选能力):管理账号/org 全配才可用;空 = 平台不启用
    # 该能力,项目设置页显示离线提示而非报错
    langfuse_base_url: str = "http://127.0.0.1:3000"
    # 浏览器直达地址(「可观测 ↗」链接用);空=回落 base_url(仅本机可达时够用)
    langfuse_public_url: str = ""
    # LoongSuite Pilot 回灌的 Langfuse 集中项目 id(采集基座机器级,所有项目归此池)
    langfuse_collector_project_id: str = ""
    langfuse_admin_email: str = ""
    langfuse_admin_password: str = ""
    langfuse_org_id: str = ""

    # open-workd 节点失联阈值(秒):超过该时长无心跳即展示 stale;不得低于两个心跳间隔
    open_workd_stale_after_sec: int = 90
    # 仅测试:允许带 doctor_fake 标记的节点注册/握手(端到端测试在无 Docker 的机器上用);
    # 生产必须保持 False,否则节点可绕过接管评估
    open_workd_allow_doctor_fake: bool = False
    # 节点运行包目录(deploy/node_bundle.py 的产出);空 = 缺省探测 apps/open-workd/dist
    open_workd_dist: str = ""

    # 能力隧道的模型网关上游地址;空 = 用 infrastructure/model_gateway 解析出的网关 base URL。
    # 端到端测试用它指向假网关(真实凭据仍由控制面注入)
    open_workd_tunnel_gateway_url: str = ""
    # 能力隧道的审批上游地址;空 = 本进程回环 http://127.0.0.1:8300
    open_workd_tunnel_approvals_url: str = ""

    # 前端构建产物目录(存在则由本服务托管;留空探测 ../web/dist)
    web_dist: Path | None = None

    @model_validator(mode="after")
    def _check_open_workd_stale_after(self) -> "Settings":
        if self.open_workd_stale_after_sec < MIN_OPEN_WORKD_STALE_AFTER_SEC:
            raise ValueError(
                f"OGW_OPEN_WORKD_STALE_AFTER_SEC={self.open_workd_stale_after_sec} is too small: "
                f"must be >= {MIN_OPEN_WORKD_STALE_AFTER_SEC} (2 x heartbeat interval "
                f"{HEARTBEAT_INTERVAL_SECONDS}s), otherwise connected nodes flap to stale"
            )
        return self
