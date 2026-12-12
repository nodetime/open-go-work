"""消息流水、提交、审批账本仓储。

自 repositories.py 拆出(原文件超出 500 行规范);对外仍从 infrastructure.repositories 导入。
"""
from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import cast

from sqlalchemy import Engine, func, select
from sqlalchemy import update as sa_update
from sqlalchemy.orm import Session

from domain.ledger import MessageDelivery, MessageRecord
from domain.message import InboundMessage
from infrastructure.db_base import (
    Base,  # Base 已抽 db_base(2026-11-23 解环);re-export 保旧
)
from infrastructure.orm_rows import (
    ApprovalDecisionRow,
    MessageDeliveryRow,
    MessageRecordRow,
    MessageSubmissionRow,
)


class SqliteMessageLedger:
    """线程安全:SQLite 引擎 + 短事务;每次调用独立 Session 提交。

    schema 演化走 Alembic(migrations/);此处 create_all 仅服务测试内存库,
    对已迁移的生产库幂等无操作。
    """

    def __init__(self, engine: Engine) -> None:
        Base.metadata.create_all(engine)
        self._engine = engine

    def last_inbound_at(self, senders: Sequence[str]) -> dict[str, datetime]:
        """一批会话各自最近一条入站消息的时间(一条 GROUP BY),没有消息的不出现。"""
        if not senders:
            return {}
        stmt = (
            select(MessageRecordRow.sender, func.max(MessageRecordRow.created_at))
            .where(MessageRecordRow.direction == "in", MessageRecordRow.sender.in_(list(senders)))
            .group_by(MessageRecordRow.sender)
        )
        with Session(self._engine) as session:
            return {sender: at for sender, at in session.execute(stmt).all()}

    def record_inbound(self, msg: InboundMessage) -> int:
        with Session(self._engine) as session:
            row = MessageRecordRow(
                direction="in",
                sender=msg.sender,
                text=msg.text,
                status="pending",
                sender_name=msg.sender_name,
            )
            session.add(row)
            session.commit()
            return int(row.id)

    def annotate_inbound(self, record_id: int, *, project_id: int, session_id: int) -> None:
        """入站发号后回填归属维度(路由定位到项目/会话时调用)。"""
        with Session(self._engine) as session:
            row = session.get(MessageRecordRow, record_id)
            if row is None:
                return
            row.project_id = project_id
            row.session_id = session_id
            session.commit()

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
        """出站落账,返回行 id:发送前以 sending 占位,终态由 finish_outbound 补。"""
        with Session(self._engine) as session:
            row = MessageRecordRow(
                direction="out",
                sender=sender,
                text=text,
                status=status,
                sender_name=sender_name,
                duration_sec=duration_sec,
                detail=detail,
                in_reply_to=in_reply_to,
                project_id=project_id,
                session_id=session_id,
            )
            session.add(row)
            session.commit()
            return row.id or 0

    def finish_outbound(
        self, record_id: int, *, status: str, duration_sec: float = 0.0
    ) -> None:
        """补出站终态与耗时(占位时未知;幂等,终态可覆写 failed)。"""
        with Session(self._engine) as session:
            row = session.get(MessageRecordRow, record_id)
            if row:
                row.status = status
                row.duration_sec = duration_sec
                session.commit()

    def fail_stale_sending(self, detail: str = "服务重启,发送中断") -> int:
        """启动清扫:上次进程中途崩溃/被杀留下的 sending 占位行终态化。

        两段式落账(sending → 发送 → 终态)的中途死亡没有善后窗口,
       不清扫则流水页永远显示"发送中"。返回清扫行数。
        """
        with Session(self._engine) as session:
            r = session.execute(
                sa_update(MessageRecordRow)
                .where(MessageRecordRow.direction == "out",
                       MessageRecordRow.status == "sending")
                .values(status="failed", detail=detail)
            )
            session.commit()
            return int(r.rowcount or 0)  # type: ignore[attr-defined]  # delete() 返回 CursorResult,运行时保证有 rowcount

    def add_delivery(
        self,
        record_id: int | None,
        *,
        channel: str,
        status: str,
        detail: str = "",
        source: str = "reply",
    ) -> None:
        """IM 投递回执:发送出口程序调用;api_push 类孤儿交付 record_id 为空。"""
        with Session(self._engine) as session:
            session.add(
                MessageDeliveryRow(
                    record_id=record_id, channel=channel, status=status,
                    detail=detail[:256], source=source,
                    delivered_at=datetime.now(UTC),
                )
            )
            session.commit()

    def deliveries_of(
        self, record_ids: list[int]
    ) -> dict[int, list[MessageDelivery]]:
        """批量取交付回执:一条 IN 查询,消息列表聚合防 N+1。"""
        if not record_ids:
            return {}
        with Session(self._engine) as session:
            rows = (
                session.scalars(
                    select(MessageDeliveryRow)
                    .where(MessageDeliveryRow.record_id.in_(record_ids))
                    .order_by(MessageDeliveryRow.id)
                )
                .all()
            )
            out: dict[int, list[MessageDelivery]] = {}
            for r in rows:
                if r.record_id is None:
                    continue
                out.setdefault(r.record_id, []).append(
                    MessageDelivery(
                        id=r.id, record_id=r.record_id, channel=r.channel,
                        status=r.status, detail=r.detail, source=r.source,
                        delivered_at=r.delivered_at,
                    )
                )
            return out

    def list_recent(
        self,
        limit: int = 50,
        direction: str | None = None,
        project_id: int | None = None,
        session_id: int | None = None,
    ) -> list[MessageRecord]:
        stmt = select(MessageRecordRow).order_by(MessageRecordRow.id.desc()).limit(limit)
        if direction:
            stmt = stmt.where(MessageRecordRow.direction == direction)
        if project_id is not None:
            stmt = stmt.where(MessageRecordRow.project_id == project_id)
        if session_id is not None:
            stmt = stmt.where(MessageRecordRow.session_id == session_id)
        with Session(self._engine) as session:
            rows = session.scalars(stmt).all()
        return [self._to_record(r) for r in rows]

    @staticmethod
    def _to_record(r: MessageRecordRow) -> MessageRecord:
        return MessageRecord(
            direction=r.direction,
            sender=r.sender,
            text=r.text,
            status=r.status,
            sender_name=r.sender_name,
            duration_sec=r.duration_sec,
            detail=r.detail,
            in_reply_to=r.in_reply_to,
            record_id=r.id,
            created_at=r.created_at,
        )


class SqliteMessageSubmissionStore:
    """实现 MessageSubmissionStore 协议:提交行的创建与状态迁移。

    写入点与 /api/chat 对齐:受理前 create(queued)、后台轮起跑 mark(running)、
    终态(含失败)mark(settled);mark 失败安全——记账不得反噬消息链路。
    """

    def __init__(self, engine: Engine) -> None:
        from sqlalchemy import Table
        Base.metadata.create_all(
            engine, tables=[cast(Table, MessageSubmissionRow.__table__)]
        )  # 只建本族表:老库增量,不动他表
        self._engine = engine

    def create(
        self, session_id: int, turn_no: int, msg_uuid: str | None, text: str
    ) -> int:
        """受理即落 queued;返回行 id(终态迁移的锚)。"""
        with Session(self._engine) as s:
            row = MessageSubmissionRow(
                session_id=session_id, turn_no=turn_no, msg_uuid=msg_uuid,
                text=text[:4000], state="queued",
            )
            s.add(row)
            s.commit()
            return row.id

    def mark(self, sub_id: int, state: str, *, detail: str = "") -> None:
        """状态迁移;settled 一并落 settled_at(有始有终的时间线)。"""
        with Session(self._engine) as s:
            row = s.get(MessageSubmissionRow, sub_id)
            if row is None:
                return
            row.state = state
            if detail:
                row.detail = detail[:4000]
            if state == "settled":
                row.settled_at = datetime.now(UTC)
            s.commit()

    def interrupt_stale(self, *, detail: str) -> int:
        """重启恢复:遗留 queued/running 全部标 interrupted;返回行数。

        不重投(重启常是发版,重投=重复执行);消息文本在事件账本可见,
        用户可重发——这就是「重启不静默丢消息」。
        """
        with Session(self._engine) as s:
            n = s.execute(
                sa_update(MessageSubmissionRow)
                .where(MessageSubmissionRow.state.in_(("queued", "running")))
                .values(state="interrupted", detail=detail[:4000])
            ).rowcount  # type: ignore[attr-defined]  # update() 返回 CursorResult
            s.commit()
            return n or 0

    def list_of(self, session_id: int) -> list[MessageSubmissionRow]:
        """该会话的提交行(时间序)——测试与排障直查,无 API 暴露。"""
        with Session(self._engine) as s:
            return list(s.scalars(
                select(MessageSubmissionRow)
                .where(MessageSubmissionRow.session_id == session_id)
                .order_by(MessageSubmissionRow.id.asc())
            ).all())


class ApprovalLedgerStore:
    """ApprovalLedger 端口实现:两写一读都不阻塞调用方(失败由服务层吞)。"""

    def __init__(self, engine: Engine) -> None:
        Base.metadata.create_all(engine)
        self._engine = engine

    def insert_pending(self, *, session_id: str, project_id: int | None, sender: str,
                       kind: str, tool_name: str, input_json: str,
                       question_text: str) -> int:
        with Session(self._engine) as s:
            row = ApprovalDecisionRow(
                session_id=session_id, project_id=project_id, sender=sender,
                kind=kind, tool_name=tool_name, input_json=input_json,
                question_text=question_text)
            s.add(row)
            s.commit()
            return row.id

    def mark_final(self, ledger_id: int, *, status: str, verdict: str,
                   answer_message: str, source: str) -> None:
        with Session(self._engine) as s:
            row = s.get(ApprovalDecisionRow, ledger_id)
            if row is None:
                return
            row.status = status
            row.verdict = verdict
            row.answer_message = answer_message
            row.decide_source = source
            row.decided_at = datetime.now(UTC)
            s.commit()
