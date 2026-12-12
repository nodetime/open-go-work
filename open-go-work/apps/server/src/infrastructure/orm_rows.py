"""ORM 行模型(全部表定义集中于此:建表一次到位,各仓储按需引用)。

自 repositories.py 拆出(原文件超出 500 行规范);对外仍从 infrastructure.repositories 导入。
"""
from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from infrastructure.db_base import (
    Base,  # Base 已抽 db_base(2026-11-23 解环);re-export 保旧
)


class ContactRow(Base):
    """通讯录:sender id -> 备注名 + context_token(iLink 只给匿名 user_id)。"""

    __tablename__ = "contact"

    sender: Mapped[str] = mapped_column(String(64), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(64))
    context_token: Mapped[str] = mapped_column(String(256), default="")
    updated_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))


class ProjectRow(Base):
    """项目 = 控制平面锚点:会话/工作区/技能包/流水全挂它上面。"""

    __tablename__ = "project"
    __table_args__ = (UniqueConstraint("sender", "name"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    # 微信回信地址(e020 起语义降级:归属在 tenant_id,列转可空——IM 通道
    # 子域的投递配置,不配拥有特殊位;现有代码路径照填,行为零变化)
    sender: Mapped[str | None] = mapped_column(String(64), index=True)
    name: Mapped[str] = mapped_column(String(32))
    cwd: Mapped[str] = mapped_column(String(256))
    executor: Mapped[str] = mapped_column(String(16), default="local")
    # 归属换血(e020 多租户):租户 + 所有者才是归属主键
    tenant_id: Mapped[int | None] = mapped_column(default=None, index=True)
    owner_user_id: Mapped[int | None] = mapped_column(default=None)
    # 双名(e021):slug=英文标识(必填全局唯一);name=显示名(可中文)
    slug: Mapped[str] = mapped_column(String(48), unique=True)
    # 指针语义由 store 层维护(失效允许、有回退),不加库级 FK 与迁移对齐
    # (e008 迁移即裸列;SQLite 补 FK 需重建表,代价大于收益)
    current_session_id: Mapped[int | None] = mapped_column(default=None)
    # 项目级观测(e012):Langfuse 项目锚(id 不随改名变)+ 开关
    langfuse_project_id: Mapped[str | None] = mapped_column(
        String(64), default=None)
    observability_enabled: Mapped[int] = mapped_column(
        default=0, server_default="0")
    # e023:归属节点,空 = 服务器。迁移里带 FK;ORM 不声明 FK,避免本表的
    # create_all 依赖 open_workd 域表先入 metadata(同 current_session_id 的取舍)
    node_id: Mapped[int | None] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))


class SenderStateRow(Base):
    """每人的当前项目指针。"""

    __tablename__ = "sender_state"

    sender: Mapped[str] = mapped_column(String(64), primary_key=True)
    current_project_id: Mapped[int] = mapped_column()
    updated_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))


class ImEndpointRow(Base):
    """IM 端点(一个会话:单聊或群,键即 sender)及其所有者。

    有所有者的端点按「租户+所有者」共用项目池,而不是每个 sender 一个「默认」项目。
    P1 会在此表加 pinned_project_id(把端点固定到某个项目)。"""

    __tablename__ = "im_endpoint"

    sender: Mapped[str] = mapped_column(String(128), primary_key=True)
    channel: Mapped[str] = mapped_column(String(16))
    tenant_id: Mapped[int | None] = mapped_column(default=None)
    owner_user_id: Mapped[int | None] = mapped_column(default=None)
    first_seen_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))
    last_seen_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))
    kind: Mapped[str] = mapped_column(String(8), default="")  # p2p | group;首条消息前未知为空
    display_name: Mapped[str] = mapped_column(String(64), default="")  # 群名或对方昵称


class ChatSessionRow(Base):
    """会话(一等实体):项目下的对话线,--resume 锚点在其 cc_session_id。"""

    __tablename__ = "chat_session"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("project.id"), index=True)
    title: Mapped[str] = mapped_column(String(64), default="")
    cc_session_id: Mapped[str | None] = mapped_column(String(128), default=None)
    sid_origin: Mapped[str] = mapped_column(String(16), default="cc", server_default="cc")
    model_alias: Mapped[str | None] = mapped_column(String(64), default=None)
    permission_mode: Mapped[str | None] = mapped_column(String(16), default=None)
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
    context_window: Mapped[int | None] = mapped_column(default=None)  # None=自动映射
    created_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))
    updated_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))


class MessageDeliveryRow(Base):
    """IM 投递回执:发送出口自动落账,模型链路物理隔离(不产生此表数据)。"""

    __tablename__ = "message_delivery"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    record_id: Mapped[int | None] = mapped_column(default=None, index=True)
    channel: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(8), index=True)
    detail: Mapped[str] = mapped_column(String(256), default="")
    source: Mapped[str] = mapped_column(String(16), default="reply")
    delivered_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))


class MessageRecordRow(Base):
    __tablename__ = "message_record"
    __table_args__ = (Index("ix_message_record_created", "created_at"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    direction: Mapped[str] = mapped_column(String(4))  # in | out
    sender: Mapped[str] = mapped_column(String(64), index=True)
    text: Mapped[str] = mapped_column(default="")
    status: Mapped[str] = mapped_column(String(16), default="", index=True)
    sender_name: Mapped[str] = mapped_column(String(64), default="")
    duration_sec: Mapped[float] = mapped_column(default=0.0)
    detail: Mapped[str] = mapped_column(String(200), default="")
    in_reply_to: Mapped[int | None] = mapped_column(default=None)
    project_id: Mapped[int | None] = mapped_column(default=None, index=True)
    session_id: Mapped[int | None] = mapped_column(default=None, index=True)
    created_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))


class SkillPackRow(Base):
    """技能包目录:name 即 pack_root 下的目录名(--plugin-dir 白名单键)。"""

    __tablename__ = "skill_pack"

    name: Mapped[str] = mapped_column(String(32), primary_key=True)
    title: Mapped[str] = mapped_column(String(64), default="")
    alias: Mapped[str] = mapped_column(String(32), default="")
    keywords: Mapped[str] = mapped_column(String(256), default="")  # 逗号分隔
    updated_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))


class ProjectPackRow(Base):
    """项目开通关系:project x pack,可标记常驻(always_on 每次执行都挂载)。"""

    __tablename__ = "project_pack"

    project_id: Mapped[int] = mapped_column(
        ForeignKey("project.id"), primary_key=True
    )
    name: Mapped[str] = mapped_column(
        String(32), primary_key=True, foreign_keys="skill_pack.name"
    )
    always_on: Mapped[bool] = mapped_column(default=False)
    granted_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))


class PlanRequestRow(Base):
    """待审批方案(Plan 模式)。"""

    __tablename__ = "plan_request"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    sender: Mapped[str] = mapped_column(String(64), index=True)
    plan_text: Mapped[str] = mapped_column(Text)
    session_id: Mapped[str | None] = mapped_column(String(128))
    cwd: Mapped[str | None] = mapped_column(String(256))
    status: Mapped[str] = mapped_column(String(16), default="pending")
    result: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))


class TurnEventRow(Base):
    """一轮工作的事件流(ADR-001):seq 原子分配,outbound_id 外键闭环回执。

    payload TEXT 存原始事件 JSON(全量保真);kind/tool/text 提升列
    让渲染与过滤不碰 JSON——SQLite 无 JSONB,查询模式(WHERE session_id
    ORDER BY seq)由 B-tree 完整覆盖。
    """

    __tablename__ = "turn_event"
    __table_args__ = (UniqueConstraint("session_id", "seq", name="uq_turn_seq"),)
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    session_id: Mapped[int] = mapped_column(index=True)
    turn_no: Mapped[int] = mapped_column(default=1)
    seq: Mapped[int] = mapped_column()
    kind: Mapped[str] = mapped_column(String(16))
    tool: Mapped[str] = mapped_column(String(64), default="")
    text: Mapped[str] = mapped_column(Text, default="")
    payload: Mapped[str] = mapped_column(Text, default="")
    # P0 uuid 对账(2026-12-02):msg_uuid 只进 prompt 行、absorbed_uuids 只进
    # result 行——均可空不回填,旧数据语义不变;详情见 domain/turn_event.py
    msg_uuid: Mapped[str | None] = mapped_column(Text, default=None)
    absorbed_uuids: Mapped[str | None] = mapped_column(Text, default=None)
    outbound_id: Mapped[int | None] = mapped_column(default=None, index=True)
    trace_id: Mapped[str] = mapped_column(Text, default="")  # T2:轮 trace,时间线可查
    created_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))


class MessageSubmissionRow(Base):
    """一次 Web 链提交(P5 记账级 durable):/api/chat 受理即落一行。

    state: queued → running → settled | interrupted。settled 吸收正常与失败
    结算(每条提交有始有终);interrupted 由取消(关停)与重启恢复(startup
    批量终态化遗留行)写入,不重投——消息文本在事件账本可见,用户可重发。
    """

    __tablename__ = "message_submission"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    session_id: Mapped[int] = mapped_column(index=True)
    turn_no: Mapped[int] = mapped_column(default=0)
    msg_uuid: Mapped[str | None] = mapped_column(Text, default=None)
    text: Mapped[str] = mapped_column(Text, default="")
    state: Mapped[str] = mapped_column(String(16), default="queued", index=True)
    detail: Mapped[str] = mapped_column(Text, default="")
    submitted_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))
    settled_at: Mapped[datetime | None] = mapped_column(default=None)


# 端口登记(PortRegistryRow/SqlitePortRegistry)已迁 site 域
# (modules/site/infrastructure/port_registry.py;2026-11-23);Row 的表注册
# 仍挂本模块 Base(alembic metadata 单源,故 port_registry 反向 import 本
# 模块取 Base——此处不可再 re-export 域符号,会成环)。旧消费方直接改走
# `from modules.site.infrastructure.port_registry import ...`。






class ApprovalDecisionRow(Base):
    """人机决策底稿(ADR-016 D3):AI 问人的每次提问与人的裁决,全量保留。

    内存审批表管实时;本表管事实——重启不丢,迭代二多项目决策台直取。
    """

    __tablename__ = "approval_decision"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(String(128), default="", index=True)
    project_id: Mapped[int | None] = mapped_column(ForeignKey("project.id"), default=None)
    sender: Mapped[str] = mapped_column(String(128), default="")
    kind: Mapped[str] = mapped_column(String(16))  # question/plan/permission
    tool_name: Mapped[str] = mapped_column(String(64))
    input_json: Mapped[str] = mapped_column(Text, default="{}")
    question_text: Mapped[str] = mapped_column(String(500), default="")  # 冗余摘要,免解析
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending/decided/timeout
    verdict: Mapped[str | None] = mapped_column(String(8), default=None)  # allow/deny
    answer_message: Mapped[str] = mapped_column(Text, default="")
    decide_source: Mapped[str] = mapped_column(String(24), default="")  # web/wechat/auto_*
    created_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))
    decided_at: Mapped[datetime | None] = mapped_column(default=None)
