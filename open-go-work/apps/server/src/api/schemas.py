"""接口层 DTO(Pydantic 仅在此层出现,domain 保持纯 Python)。"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class MessageRecordItem(BaseModel):
    record_id: int
    direction: str  # "in" | "out"
    sender: str
    sender_name: str
    text: str
    status: str
    duration_sec: float
    detail: str
    in_reply_to: int | None
    created_at: str | None
    deliveries: list[DeliveryItem] = []  # IM 投递回执(出站才有;无 = 没走 IM)


class ContactItem(BaseModel):
    sender: str
    display_name: str


class SkillPackItem(BaseModel):
    name: str
    title: str
    alias: str
    keywords: list[str]
    always_on: bool


class MachineRef(BaseModel):
    """项目归属机器的展示快照(id="server" 为服务器);availability 驱动前端禁用与提示。"""

    id: str
    kind: str
    name: str
    online: bool
    availability: str
    reason: str
    model_source: str | None = None


class ProjectItem(BaseModel):
    id: int
    sender: str
    name: str
    cwd: str
    executor: str
    current: bool
    pack_count: int
    has_session: bool
    node_id: int | None = None
    machine: MachineRef | None = None


class SessionItem(BaseModel):
    """会话列表项:has_history = 有 --resume 锚点;is_current = 项目当前指针指向它。"""

    id: int
    project_id: int
    title: str
    cc_session_id: str | None
    has_history: bool
    model_alias: str | None
    permission_mode: str | None  # 会话三模式:auto/plan/bypass;null = auto
    is_current: bool
    updated_at: str


class SessionPatchIn(BaseModel):
    """会话补丁:用 pydantic 的 fields_set 区分「未传」与「传 null」。

    title 未传 = 不动,传 null = 422(标题不可清空);model_alias 未传 = 不动,
    传 null = 清除(跟随默认);permission_mode 未传 = 不动,传 null = auto,
    非法值 422。路由经 model_dump(exclude_unset=True) 消费。
    """

    title: str | None = None
    model_alias: str | None = None
    permission_mode: str | None = None


class RewindIn(BaseModel):
    """回滚请求:anchor_text 非空时以文本定位截断点(轮号错位的治根方案,
    界面显示什么消息就回滚到它之前);空则用 turn_no。"""

    turn_no: int = 0
    anchor_text: str = ""  # 非空以文本定位截断点(治轮号错位);空用 turn_no


class ChatIn(BaseModel):
    """Web 对话入参:锚定项目,一条指令;session_id 显式携带(缺省走项目当前线)。"""

    project_id: int
    text: str
    session_id: int | None = None
    attachments: list[str] = []  # 项目内相对路径(经 /upload 上传),拼进 prompt
    # Interrupt & send:忙会话打断转向(当前工作被放弃,上下文保留,新指令
    # 立即跑)。缺省 False=不打断(并入当前轮/排下一轮,由 CC 决定)
    interrupt: bool = False


class ChatOut(BaseModel):
    """Web 对话出参。

    P4 起主路径发送即返回:async_=True,reply 恒空串,带 turn_no/msg_uuid/
    state(受理那一刻的状态,后续由事件账本驱动,界面经 /turns + WS 拿回)。
    即时分支(/compact、微信指令引导)仍是同步形态:async_=False、reply 有值;
    plan_id 仅同步形态可能出现(兼容旧读取方;方案模式轮的待审方案改经
    /api/chat/pending-plan 轮询挂卡)。
    """

    reply: str
    duration_sec: float = 0.0
    plan_id: int | None = None
    async_: bool = False
    turn_no: int | None = None
    msg_uuid: str | None = None
    state: str | None = None


class StatusResponse(BaseModel):
    state: str
    logged_in: bool
    qrcode_url: str | None
    last_error: str | None
    last_message_at: float | None
    stats: dict[str, int]
    queue_size: int
    uptime_sec: float


class GatewayStatus(BaseModel):
    """LiteLLM 网关状态:off | starting | running | failed。

    port:local=本地监听口;external=外部端点 URL 解析口(ADR-014,
    https/http 缺省按 scheme 兜底 443/80)。"""

    state: str
    port: int


class ModelItem(BaseModel):
    """模型目录条目:api_key 永不回传,has_key 仅表示已配置(三不原则)。

    synced(2026-12-06 表驱动):该别名当前是否在网关名单里(external 形态
    实时查 /v1/models);True=绿点已生效,False=黄点已落账未同步,
    None=未知(网关不可达)或不适用(local 形态走 yaml 渲染,无此概念)。
    """

    id: int
    alias: str
    litellm_model: str
    base_url: str
    has_key: bool
    is_default: bool
    is_vision: bool
    enabled: bool
    remark: str
    context_window: int = 0  # 上下文窗口(token);0 = 自动映射
    synced: bool | None = None


class ModelCreateIn(BaseModel):
    """新增模型:alias 即 --model 值;is_default/is_vision 置位时收回旧行唯一位。"""

    alias: str
    litellm_model: str
    base_url: str = ""
    api_key: str = ""
    is_default: bool = False
    is_vision: bool = False
    enabled: bool = True
    remark: str = ""
    context_window: int = 0  # 0 = 自动映射(水位环按模型名兜底)


class ModelDraftProbeIn(BaseModel):
    """表单直测(保存前试连):id 带上且 api_key 留空时,用库存条目的凭据。"""

    id: int | None = None
    alias: str = ""
    litellm_model: str = ""
    base_url: str = ""
    api_key: str = ""


class ModelPatchIn(BaseModel):
    """模型补丁:exclude_unset 语义,未传不动。

    api_key 传非空 = 更新,传空串 = 不变——不允许经 PATCH 清除 key(清除走 DELETE);
    字段显式传 null 无契约,路由层一律 422;alias 不支持修改(删除重建),显式拒绝。
    """

    alias: str | None = None
    litellm_model: str | None = None
    base_url: str | None = None
    api_key: str | None = None
    is_default: bool | None = None
    is_vision: bool | None = None
    enabled: bool | None = None
    remark: str | None = None
    context_window: int | None = None  # 传 0 = 清回自动映射(null 与未传同义被拒)


class ModelsResponse(BaseModel):
    """模型目录 + 网关状态(管理台模型页一屏取全)。"""

    gateway: GatewayStatus
    models: list[ModelItem]


class GatewaySyncResponse(BaseModel):
    """手动对账结果(2026-12-06 表驱动,决策 D3 c 的手动兜底)。"""

    state: str
    port: int
    synced: list[str]
    removed: list[str]
    failed: list[str]


class ProbeResultOut(BaseModel):
    """单模型探测结果:2xx 即通(思考模型不吐字也算链路通)。"""

    ok: bool
    latency_ms: int
    detail: str


class UpstreamModelItem(BaseModel):
    """上游模型:id 即裸模型名;in_catalog 标注是否已入库(按 alias 匹配)。"""

    id: str
    in_catalog: bool


class UpstreamModelsResponse(BaseModel):
    """上游模型列表 + 所用凭据的 base_url(前端入库时预填同凭据)。"""

    base_url: str
    models: list[UpstreamModelItem]


class PlanCreateIn(BaseModel):
    """Web 版 /plan:同步出方案存待审(按钮审批 + 轮询在独立端点)。

    hot=True 走热审批(桥内批准同进程续跑);桥不可用自动落回同步两段式。
    """

    project_id: int
    session_id: int | None = None
    text: str
    hot: bool = True


class PlanItem(BaseModel):
    """方案视图:status 终态(done/failed)时 result 有值。"""

    id: int
    status: str  # pending / running / done / failed / cancelled / expired / superseded
    plan_text: str
    result: str
    session_id: str | None
    # 聊天线库 id(create 响应专带):未选会话发起时后端建了新线,前端
    # 锚定它 5s 事件轮询才启动——热 plan 后台跑,轮询是流上屏唯一通道
    chat_session_id: int | None = None


class PlanDirIn(BaseModel):
    """项目级计划目录:相对项目根的路径;空串=清除(回退全局)。"""

    plan_dir: str = ""


class ApprovalCreateIn(BaseModel):
    """桥提交:CC 的权限/计划/提问(tool_name + 原始 input)。

    session_id=宿主 CC 进程的会话标识(env 注入,ADR-016 D2);
    空串=旧桥/独立跑桥,归全局审批。
    """

    tool_name: str
    input: dict = {}
    session_id: str = ""


class ApprovalDecideIn(BaseModel):
    """前端裁决:answer=代答(AskUserQuestion),message 为用户选择。"""

    verdict: str  # allow / deny / answer
    message: str = ""


class FileEntryItem(BaseModel):
    """目录一行:目录在前、名称排序(emoji/中文按码点)。"""

    name: str
    is_dir: bool
    size: int
    mtime: float


class FileContentItem(BaseModel):
    """读结果三态:encoding = text | image | binary;截断仅文本(64KB)。"""

    encoding: str
    content: str
    truncated: bool
    size: int


class FileSaveIn(BaseModel):
    """编辑保存:父目录不存在自动建;path 越界 404。"""

    path: str
    content: str


class FileSearchItemItem(BaseModel):
    """按文件名搜索的一行命中:path 为项目相对路径。"""

    path: str
    is_dir: bool
    size: int


class FileSearchResponse(BaseModel):
    """文件名搜索结果:truncated=命中超上限;partial=树没走完(无结果不可信)。"""

    items: list[FileSearchItemItem]
    truncated: bool
    partial: bool


class GrepHitItem(BaseModel):
    """全文搜索一行命中:line 为 1-based 行号(openAt 跳转直接可用)。"""

    path: str
    line: int
    text: str


class GrepResponse(BaseModel):
    """全文搜索结果:truncated=命中超上限(「太多匹配」而非「无匹配」)。"""

    hits: list[GrepHitItem]
    truncated: bool


class MkdirIn(BaseModel):
    """新建目录(parents 语义)。"""

    path: str


class DailyPoint(BaseModel):
    """一日四维消耗(本地时区,缺日补零)——多序列折线图。"""

    date: str
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read: int = 0
    cache_creation: int = 0
    total: int = 0


class SessionUsage(BaseModel):
    """一个会话的消耗;title 来自 chat_session,未映射用锚点截短。"""

    cc_session_id: str
    title: str
    requests: int
    total: int


class UsageRow(BaseModel):
    """一个项目(或合计/模型)的 token 消耗;project_id 空 = 工作区在项目已删。

    模型行(2026-12-06 用量细化):project_key/name = 模型别名,
    vendor = 供应商标签(model_config.base_url 域名推导,如「智谱/DeepSeek」)。
    """

    project_key: str
    project_id: int | None
    name: str
    requests: int
    input_tokens: int
    output_tokens: int
    cache_read: int
    cache_creation: int
    total: int
    models: dict[str, int]
    vendor: str = ""
    daily: list[DailyPoint] = []
    sessions: list[SessionUsage] = []


class HeatCell(BaseModel):
    """热力气泡:(本地日, 小时段) → total。"""

    date: str
    hour: int
    total: int


class UsageResponse(BaseModel):
    """全局用量:各项目 + 合计 + 全局热力(天x小时)。

    models(2026-12-06 细化):按模型聚合的行(daily 四维逐日 + vendor 标签),
    供「聚合/单模型/供应商」曲线筛选与模型对比。
    """

    projects: list[UsageRow]
    total: UsageRow
    models: list[UsageRow] = []
    heatmap: list[HeatCell] = []


class QualityStat(BaseModel):
    """一组轮次的时序分布(token 质量指标)。

    ttft=首 token 延迟(start→首个 text/thinking);queue=排队(prompt→start);
    gen=纯生成时长(首 token→result)。三指标各带 P50/P95/P99/均值
    (2026-12-06 丰富化)。tps=输出吞吐(output_tokens/gen,排除 <200ms
    零头轮)。

    None = 无有效样本(不是 0):glm-5.3 等模型部分链路不记 start 事件,
    排队值 100% 缺失——界面如实显示「—」。api_ms 不出(duration_api_ms
    实测为会话累计,非单轮值,展示会误导)。
    """

    samples: int
    ttft_p50_ms: int | None
    ttft_p95_ms: int | None
    ttft_p99_ms: int | None = None
    ttft_avg_ms: int | None = None
    queue_p50_ms: int | None = None
    queue_p95_ms: int | None = None
    queue_p99_ms: int | None = None
    queue_avg_ms: int | None = None
    gen_p50_ms: int | None = None
    gen_p95_ms: int | None = None
    gen_p99_ms: int | None = None
    gen_avg_ms: int | None = None
    tps_p50: int | None = None
    output_p50: int | None = None


class HistBucket(BaseModel):
    """直方图一桶:label 档位文案;lo_ms 桶下界(前端画参考线定位用)。"""

    label: str
    lo_ms: int
    count: int


class LatencyHistogram(BaseModel):
    """时序直方图(对数分档,尾部到 30 分钟)+ P50/P95/P99 参考线。

    分位为 None = 该组无有效样本(前端不画参考线)。
    """

    buckets: list[HistBucket]
    p50_ms: int | None
    p95_ms: int | None
    p99_ms: int | None
    samples: int


class BreakdownSlice(BaseModel):
    """饼图扇区:name + value + 请求数(供应商/模型视角带;四维视角不带)。"""

    name: str
    value: int
    requests: int = 0
    vendor: str = ""


class UsageBreakdown(BaseModel):
    """用量构成三视角饼图(按供应商/按模型/四维),按量降序,零值不出。"""

    by_vendor: list[BreakdownSlice]
    by_model: list[BreakdownSlice]
    by_dim: list[BreakdownSlice]


class QualityDaily(BaseModel):
    """日趋势点:首 token P50(质量折线)。"""

    date: str
    samples: int
    ttft_p50_ms: int


class QualityResponse(BaseModel):
    """近 30 天 token 质量:整体 + 按模型 + 日趋势。"""

    overall: QualityStat
    models: dict[str, QualityStat]
    daily: list[QualityDaily]
    # 2026-12-06 丰富化:直方图(整体 + 逐模型)+ 饼图构成
    hist_ttft: LatencyHistogram | None = None
    hist_ttft_by_model: dict[str, LatencyHistogram] = {}
    hist_gen: LatencyHistogram | None = None
    hist_gen_by_model: dict[str, LatencyHistogram] = {}
    breakdown: UsageBreakdown | None = None


class ContextPartItem(BaseModel):
    """上下文构成条目:轮次摘要 + 估算 token(弹卡明细列表用)。"""

    label: str
    tokens: int


class UsageContextResponse(BaseModel):
    """单会话:当前上下文占用 + 构成明细 + 累计消耗(上下文弹卡数据)。"""

    context_tokens: int
    requests: int
    input_tokens: int
    output_tokens: int
    cache_read: int
    model: str
    history_tokens: int = 0  # 历史消息估算(转录文本)
    fixed_tokens: int = 0  # 系统与工具推算(总量-历史,含技能包/MCP)
    breakdown: list[ContextPartItem] = []  # 最大轮次 top5
    context_limit: int = 200_000  # 模型窗口(水位环分母)


class PackMemberItem(BaseModel):
    """插件成员(技能/指令/专家):frontmatter 名称描述 + 正文预览。"""

    name: str
    description: str
    body: str


class CommandItem(BaseModel):
    """项目可用能力条目:指令(command,可 / 发送)或技能(skill,可 # 点名)。"""

    name: str
    pack: str  # "" = 项目工作区自带(.claude/commands 短名指令)
    description: str
    kind: str = "command"  # command | skill


class PackDetailItem(BaseModel):
    """插件详情:manifest + 四分结构(技能/指令/专家/连接器,产品语+技术语)。"""

    name: str
    description: str
    version: str
    skills: list[PackMemberItem]
    commands: list[PackMemberItem]
    agents: list[PackMemberItem]
    connectors: list[PackMemberItem] = []
    has_hooks: bool = False


# ---------------------------------------------------------------- 定时任务
class CronJobItem(BaseModel):
    id: int
    name: str
    cron: str
    cron_hint: str
    prompt: str
    packs: list[str]
    kind: str = "prompt"
    enabled: bool
    last_run_at: str | None = None
    next_run_at: str | None = None
    project_id: int | None = None  # 归属项目;空 = 全局默认工作区


class ScriptItem(BaseModel):
    name: str
    doc: str = ""


class OssConfigIn(BaseModel):
    access_key_id: str
    secret: str  # 只进不回:保存后界面只见掩码
    bucket: str
    endpoint: str  # 形如 oss-cn-hongkong.aliyuncs.com


class TurnsResponse(BaseModel):
    """轮次视图 + 变更指纹(seq 单调递增,前端轮询比对用)。

    oldest_seq/has_more 服务「加载更早」分页:长会话超事件窗口时,
    前端按 before_seq=oldest_seq 取更早一页前插。
    """

    fingerprint: int
    blocks: list[TurnBlockItem]
    oldest_seq: int | None = None
    has_more: bool = False
    # P1 S2 失败闸门:error 终态后排队消息暂停喂入(前端画黄条+恢复入口);
    # 无暂停/旧调用方恒 False
    queue_paused: bool = False


class CCInstallIn(BaseModel):
    version: str | None = None  # 空 = 最新版;指定即升级/回退目标


class CCVersionStatus(BaseModel):
    current: str
    latest: str
    busy: bool
    last: dict | None = None


class TurnStepItem(BaseModel):
    seq: int
    kind: str  # text(中途说的话)/thinking/tool_use/tool_result/error
    tool: str = ""
    text: str = ""
    payload: str = ""  # 原始事件详情(截断):点击步骤展开看全文;text 步骤为空(正文即 text)
    # 展示时区 ISO,毫秒 + 偏移(如 2026-12-09T00:57:55.389+08:00):前端算秒级时长
    at: str | None = None
    # 条目类型(P0 词汇表 v1,六类):组装时按工具名纯函数派生,不落库——
    # 词汇表升级即全量生效;P3 前端按此分级渲染(命令卡/文件改动卡/…)
    item_class: str = "other"
    # 调用与结果的配对 id(派生不落库):tool_use 取块 id,tool_result 取 tool_use_id,其余空串
    ref: str = ""
    # 仅 tool_result 有意义:块自报失败(命令非零退出等),界面据此标红
    is_error: bool = False


class ChangedFileItem(BaseModel):
    """轮级 diff 汇总条目(P3):该轮 file_change 步骤解析出的文件改动。"""

    path: str
    op: str  # 规范操作名:Edit / Write / MultiEdit / NotebookEdit
    # 每轮更改(参照 Orca):本轮对该文件的增删行数;CC 补丁精确,无补丁按入参估算
    added: int = 0
    removed: int = 0
    # 不精确:补丁封顶、覆盖写入算不出删除、全部替换等
    partial: bool = False


class DiffHunkItem(BaseModel):
    """统一 diff 的一个分块;行以 "+" "-" 空格开头。起始行号 0 = 未知(历史调用按入参生成)。"""

    old_start: int = 0
    old_lines: int = 0
    new_start: int = 0
    new_lines: int = 0
    lines: list[str] = []


class TurnDiffResponse(BaseModel):
    """每轮更改的单文件 diff:这一轮对 path 的各次改动按调用顺序拼接。"""

    path: str
    hunks: list[DiffHunkItem] = []
    partial: bool = False  # 有封顶、有估算,或这一轮没改过这个文件


class TurnBlockItem(BaseModel):
    """一轮 = user 气泡(prompt)+ 折叠步骤 + 最终回复(带 IM 回执)。

    state 是这一轮此刻的真实状态(前端据此决定转圈/排队/收起,不再靠
    「哪一块没有回复」猜——那是排队被当成执行中的根源):
    running=此刻正被 CC 执行(整个会话至多一块,有 start 或冷启动 60 秒内);
    queued=已收到、排在前面任务后面(只有 prompt);done=其余全部(成功、
    失败、被停止、历史轮、翻页取回的更早轮、没下文的空壳)。
    """

    turn_no: int
    prompt: str = ""
    # 提问发出时刻(prompt 事件时刻,ISO+08:00):user 气泡时间显示用;
    # 旧轮事件无时刻时为 None,前端退不显示
    prompt_at: str | None = None
    attachments: list[str] = []  # 轮附件路径(结构化,ADR-009 时间线缩略图数据源)
    # 消息级对账(P0):该轮 result 事件回显的 user_message_uuids(吸收顺序,
    # 含被并进在跑轮的排队消息);无 uuid 数据(旧轮/未回显)给空列表
    absorbed_uuids: list[str] = []
    # P1 S4 已并入标注:该轮提问被并进第 N 轮一起回答(本轮回显为空、回复
    # 挂在第 N 轮的 absorbed_uuids 上)——服务端组装时算一次,前端据此渲染
    # 「↩ 已并入第 N 轮」而不复制回复正文;未被并入为 None
    merged_into: int | None = None
    steps: list[TurnStepItem] = []  # 中间过程(thinking/工具往返;首末 text 除外)
    # P3 轮级 diff 汇总:扫该轮 file_change 的 tool_use 步骤,从 payload 解析
    # 文件路径与操作;去重按出现序(同文件后到操作覆盖),封顶 50 条。
    # 无文件改动/旧轮/脏 payload 一律空列表——增强字段不打断时间线
    changed_files: list[ChangedFileItem] = []
    reply: str = ""  # 最终 assistant 文本(轮末 text;无 result 时取 error 文本)
    reply_at: str | None = None
    duration_sec: float = 0.0  # 轮耗时:首末事件时刻差(进行中=到目前)
    deliveries: list[DeliveryItem] = []  # 外键闭环的 IM 回执
    state: Literal["running", "queued", "done"] = "done"
    # 死轮甄别补了「已中断」回复(没有 error 步骤可认):前端过程行据此写「已中断」
    interrupted: bool = False


class DeliveryItem(BaseModel):
    channel: str  # ilink / feishu / wecom / dingtalk
    status: str  # sent / failed
    detail: str = ""
    source: str = "reply"
    delivered_at: str | None = None


class CronCreateIn(BaseModel):
    name: str
    cron: str
    prompt: str
    packs: list[str] = []
    kind: str = "prompt"  # prompt=数字员工指令 / script=受控脚本(此时 prompt 为脚本名)
    project_id: int | None = None  # 归属项目:在其工作区/归属机器上执行


class CronToggleIn(BaseModel):
    enabled: bool


class CronUpdateIn(BaseModel):
    """编辑任务:字段与新建一致(整行覆写业务五字段)。"""

    name: str
    cron: str
    prompt: str
    packs: list[str] = []
    kind: str = "prompt"
    project_id: int | None = None


class CronRunItem(BaseModel):
    id: int
    job_id: int
    status: str
    started_at: str
    finished_at: str | None = None
    output: str = ""
    error: str = ""


# ---------------------------------------------------------------- git(Codex/Cursor 式人类操作)
class GitImportIn(BaseModel):
    url: str
    name: str = ""  # 缺省取仓库名
    branch: str = ""  # 缺省跟远端默认分支
    sender: str = ""  # 网页导入无 wxid,统一归 admin


class GitEntryItem(BaseModel):
    mark: str  # M/A/D/R/C/?(与 Cursor SCM 同字母语义)
    path: str


class GitRepoItem(BaseModel):
    path: str  # "" = 项目根本身;否则相对项目根(如 repos/demo-app)
    name: str


class GitRepoList(BaseModel):
    repos: list[GitRepoItem]


class GitStatusItem(BaseModel):
    is_repo: bool
    branch: str
    ahead: int
    behind: int
    entries: list[GitEntryItem]
    nested_root: str = ""  # 非空 = 目录嵌在外层仓库里(其忽略区),面板据此提示


class GitDiffItem(BaseModel):
    diff: str


class GitCommitIn(BaseModel):
    message: str
    paths: list[str] = []  # 空 = 全部(smart commit,同 Cursor)


class GitResultItem(BaseModel):
    summary: str


class GitSyncIn(BaseModel):
    op: str  # "push" | "pull"


class GitDiscardIn(BaseModel):
    paths: list[str]


class CcLinkItem(BaseModel):
    alive: bool  # False = 无长链接(冷启动);True = 池中进程活着
    busy: bool = False
    idle_sec: int = 0


class PwInstallIn(BaseModel):
    kind: str  # "lib" | "browser"
    version: str = ""  # lib 用;空=最新
    browser: str = ""  # browser 用:本机只认 chromium
    with_deps: bool = False


class PwUninstallIn(BaseModel):
    name: str
    revision: str


class PwHeadlessIn(BaseModel):
    headless: bool


# ---------------------------------------------------------------- 站点(ADR-013)
class SiteCreateIn(BaseModel):
    """发布请求:port 空缺 = 平台在 4700-4799 段分配;dir 相对项目根。"""

    name: str
    dir: str = "."
    cmd: str
    port: int | None = None


class SiteItem(BaseModel):
    """站点一行:声明 + 运行态 + 探活(项目站点卡片)。"""

    id: int
    project_id: int
    name: str
    dir: str
    cmd: str
    port: int | None
    status: str  # registered/running/paused/failed/dead
    created_at: str
    updated_at: str
    last_probe_at: str
    probe_ok: bool | None


class PortRegistryItem(BaseModel):
    """全局端口登记一行(平台级登记页):project_name 由 routes 拼(项目改名不漂)。"""

    port: int
    project_id: int
    project_name: str = ""
    site_name: str
    bind_ip: str
    status: str  # running/paused/dead/released
    registered_at: str
    last_probe_at: str
    probe_ok: bool | None


class SystemDoctorItem(BaseModel):
    """体检条目:名字/通过与否/一句详情(界面直接渲染)。"""

    name: str
    ok: bool
    detail: str = ""


class SystemDoctorOut(BaseModel):
    """一键体检(只读零副作用):服务自身/数据/依赖/网关/通道/资源。"""

    items: list[SystemDoctorItem]
    checked_at: str


class SystemRestartIn(BaseModel):
    targets: list[str]  # "app" | "gateway"
    force: bool = False  # 有在途任务时仍重启(默认拒)


class ProbeConfigIn(BaseModel):
    """自定义凭证的测活配置(声明式):语义校验与 SSRF 防护在 cred_probe_config。"""

    url: str = Field(min_length=1, max_length=500)
    method: str = "GET"
    auth: str = "bearer"
    auth_name: str = Field(default="", max_length=40)


class CredCreateIn(BaseModel):
    """手动新建凭证:名称 + 环境变量名(可空,空则系统生成)+ 值,可附测活配置。"""

    label: str = Field(min_length=1, max_length=30)
    env_key: str = Field(default="", max_length=64)  # 空 = 系统生成
    value: str = Field(min_length=1, max_length=4096)
    probe: ProbeConfigIn | None = None


class CredProbeIn(BaseModel):
    """设置/清除测活配置:probe 为 null 即清除。"""

    probe: ProbeConfigIn | None = None
