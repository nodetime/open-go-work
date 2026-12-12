"""回合事件仓储(含回合事件的绑定记录器)。

自 repositories.py 拆出(原文件超出 500 行规范);对外仍从 infrastructure.repositories 导入。
"""
from __future__ import annotations

import json
import logging
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import cast

from sqlalchemy import Engine, select
from sqlalchemy import delete as sa_delete
from sqlalchemy import update as sa_update
from sqlalchemy.orm import Session

from domain.turn_event import TurnEvent
from domain.usage import QualityTurn
from infrastructure.db_base import (
    Base,  # Base 已抽 db_base(2026-11-23 解环);re-export 保旧
)
from infrastructure.orm_rows import (
    TurnEventRow,
)
from tracectx import cur_trace


def _ms_between(a: datetime | None, b: datetime | None) -> int | None:
    """两时刻差(毫秒);任一缺失或乱序为 None——乱序(时钟回拨)不进样本。"""
    if a is None or b is None:
        return None
    d = (b - a).total_seconds() * 1000
    return int(d) if d >= 0 else None


def _turn_event(r: TurnEventRow) -> TurnEvent:
    """行 -> 领域事件(各查询共用,字段映射只写一处)。"""
    return TurnEvent(
        id=r.id, session_id=r.session_id, turn_no=r.turn_no, seq=r.seq,
        kind=r.kind, tool=r.tool, text=r.text, payload=r.payload,
        msg_uuid=r.msg_uuid, absorbed_uuids=r.absorbed_uuids,
        outbound_id=r.outbound_id, created_at=r.created_at,
    )


class SqliteTurnEventStore:
    """实现 TurnRecorder 协议:append 由库分配 seq(单写者进程内天然原子)。"""

    def __init__(self, engine: Engine) -> None:
        from sqlalchemy import Table
        Base.metadata.create_all(
            engine, tables=[cast(Table, TurnEventRow.__table__)]
        )  # 只建本族表:老库增量,不动他表
        self._engine = engine

    def begin_turn(self, session_id: int) -> int:
        """开新一轮:该会话最大轮号 +1(无事件则第 1 轮)。"""
        with Session(self._engine) as s:
            cur = s.scalars(
                select(TurnEventRow.turn_no)
                .where(TurnEventRow.session_id == session_id)
                .order_by(TurnEventRow.turn_no.desc())
                .limit(1)
            ).first()
            return (cur or 0) + 1

    def latest_turn_no(self, session_id: int) -> int | None:
        """该会话最近的轮号(无事件为 None)——P1 会话级状态事件
        (queue_resumed)的落账锚点。"""
        with Session(self._engine) as s:
            return s.scalars(
                select(TurnEventRow.turn_no)
                .where(TurnEventRow.session_id == session_id)
                .order_by(TurnEventRow.turn_no.desc())
                .limit(1)
            ).first()

    def quality_turns(self, days: int = 30, tz: int = 8) -> list[QualityTurn]:
        """近 N 天轮次时序样本(token 质量指标数据源,2 万行 150ms 级)。

        按 (session_id, turn_no) 组装四点时序:prompt(收到)→start(开跑,
        旧数据可能缺)→首个 text/thinking(首 token)→result(终态);用量取
        result payload 的 usage/modelUsage/duration_api_ms(单表全量,无需
        转录 join)。日分组键按 +8 折算(库存 naive UTC 纪律)。
        """
        from datetime import timedelta

        cutoff = datetime.now(UTC) - timedelta(days=days)
        turns: list[QualityTurn] = []
        cur: dict[tuple[int, int], dict] = {}
        with Session(self._engine) as s:
            rows = s.execute(
                select(
                    TurnEventRow.session_id,
                    TurnEventRow.turn_no,
                    TurnEventRow.kind,
                    TurnEventRow.created_at,
                    TurnEventRow.payload,
                )
                .where(TurnEventRow.created_at >= cutoff)
                .order_by(TurnEventRow.id)
            ).all()
        for session_id, turn_no, kind, at, payload in rows:
            key = (session_id, turn_no)
            g = cur.setdefault(key, {"prompt": None, "start": None, "first": None, "result": None})
            if kind == "prompt" and g["prompt"] is None:
                g["prompt"] = at
            elif kind == "start" and g["start"] is None:
                g["start"] = at
            elif kind in ("text", "thinking") and g["first"] is None:
                g["first"] = at
            elif kind == "result" and g["result"] is None:
                g["result"] = (at, payload or "")
        for g in cur.values():
            res_at, res_payload = g["result"] or (None, "")
            first, prompt, start = g["first"], g["prompt"], g["start"]
            if res_at is None or (first is None and prompt is None):
                continue  # 断头轮/无锚点:不进样本
            base = start or prompt
            usage: dict = {}
            api_ms: int | None = None
            model = "unknown"
            if res_payload:
                try:
                    d = json.loads(res_payload)
                    usage = d.get("usage") or {}
                    api_ms = d.get("duration_api_ms")
                    mu = d.get("modelUsage") or {}
                    if mu:
                        model = max(mu, key=lambda k: (mu[k] or {}).get("input_tokens", 0) or 0)
                except (json.JSONDecodeError, AttributeError):
                    pass
            ttft = _ms_between(base, first)
            turns.append(
                QualityTurn(
                    ts=(res_at + timedelta(hours=tz)).strftime("%Y-%m-%d"),
                    model=model,
                    queue_ms=_ms_between(prompt, start),
                    ttft_ms=ttft if ttft is not None and ttft >= 0 else None,
                    gen_ms=_ms_between(first, res_at),
                    api_ms=api_ms,
                    output_tokens=int(usage.get("output_tokens") or 0),
                )
            )
        return turns

    def max_seq(self, session_id: int) -> int | None:
        """该会话当前最大 seq(无事件为 None)——P2 WS tick 的便宜指纹探针:
        (session_id, seq) 唯一索引单查,变了才做全量组装。"""
        with Session(self._engine) as s:
            return s.scalars(
                select(TurnEventRow.seq)
                .where(TurnEventRow.session_id == session_id)
                .order_by(TurnEventRow.seq.desc())
                .limit(1)
            ).first()

    def _next_seq(self, s: Session, session_id: int) -> int:
        cur = s.scalars(
            select(TurnEventRow.seq)
            .where(TurnEventRow.session_id == session_id)
            .order_by(TurnEventRow.seq.desc())
            .limit(1)
        ).first()
        return (cur or 0) + 1

    def append(
        self, session_id: int, turn_no: int, *, kind: str, tool: str = "",
        text: str = "", payload: str = "",
        msg_uuid: str | None = None, absorbed_uuids: str | None = None,
    ) -> None:
        self.append_many(session_id, turn_no,
                         [dict(kind=kind, tool=tool, text=text, payload=payload,
                               msg_uuid=msg_uuid, absorbed_uuids=absorbed_uuids)])

    def append_many(
        self, session_id: int, turn_no: int, rows: list[dict],
    ) -> None:
        """批量落账(P1-7):一批一个事务、一次 max(seq),替代逐事件 fsync。

        对账两列(P0)走 r.get:缓冲行由 _BoundRecorder 拼装,中间事件
        不带这两个键,缺键即 NULL。
        """
        if not rows:
            return
        with Session(self._engine) as s:
            seq = self._next_seq(s, session_id)
            for r in rows:
                s.add(TurnEventRow(
                    session_id=session_id, turn_no=turn_no, seq=seq,
                    kind=r["kind"], tool=r["tool"][:64], text=r["text"][:4000],
                    payload=r["payload"], trace_id=r.get("trace", ""),
                    msg_uuid=r.get("msg_uuid"), absorbed_uuids=r.get("absorbed_uuids"),
                ))
                seq += 1
            s.commit()

    def bind_outbound(self, session_id: int, turn_no: int, outbound_id: int) -> None:
        """回执外键回填:该轮尚未绑定的事件统一挂上流水出站行。"""
        with Session(self._engine) as s:
            s.execute(
                sa_update(TurnEventRow)
                .where(TurnEventRow.session_id == session_id,
                       TurnEventRow.turn_no == turn_no,
                       TurnEventRow.outbound_id.is_(None))
                .values(outbound_id=outbound_id)
            )
            s.commit()

    def trim_from(self, session_id: int, turn_no: int) -> int:
        """删 turn_no >= N 的事件(rewind 截视图);返回删除行数。"""
        with Session(self._engine) as s:
            n = s.execute(
                sa_delete(TurnEventRow).where(
                    TurnEventRow.session_id == session_id,
                    TurnEventRow.turn_no >= turn_no,
                )
            ).rowcount  # type: ignore[attr-defined]  # delete() 返回 CursorResult,运行时保证
            s.commit()
            return n or 0

    def recorder_for(self, session_id: int) -> _BoundRecorder:
        """绑定会话的记录器:begin 后 append 自动带 session/turn(seq 库内分配)。"""
        return _BoundRecorder(self, session_id)

    def events_of(
        self, session_id: int, *, before_seq: int | None = None, limit: int = 200
    ) -> list[TurnEvent]:
        """seq 升序取事件(倒序分页由 before_seq 定位后正序返回)。"""
        with Session(self._engine) as s:
            q = select(TurnEventRow).where(TurnEventRow.session_id == session_id)
            if before_seq is not None:
                q = q.where(TurnEventRow.seq < before_seq)
            rows = s.scalars(q.order_by(TurnEventRow.seq.desc()).limit(limit)).all()
            return [_turn_event(r) for r in reversed(rows)]

    def events_of_turn(self, session_id: int, turn_no: int) -> list[TurnEvent]:
        """某一轮的全部事件(seq 升序):每轮更改的单文件 diff 按轮取数。"""
        with Session(self._engine) as s:
            q = select(TurnEventRow).where(
                TurnEventRow.session_id == session_id, TurnEventRow.turn_no == turn_no)
            return [_turn_event(r) for r in s.scalars(q.order_by(TurnEventRow.seq)).all()]

    def events_before(
        self, session_id: int, before_seq: int, *, from_turn_no: int, kinds: Sequence[str]
    ) -> list[TurnEvent]:
        """取 before_seq 之前、轮号不低于 from_turn_no 的指定种类事件(seq 升序)。

        /turns 窗口按 seq 硬切,起点可能落在在跑的轮中间:靠它把该轮与排在
        其后的排队消息的 prompt/start 取回来。只取状态依据 kinds,不取过程
        事件——窗口大小与翻页游标都不因此改变。
        """
        with Session(self._engine) as s:
            rows = s.scalars(
                select(TurnEventRow)
                .where(TurnEventRow.session_id == session_id,
                       TurnEventRow.seq < before_seq,
                       TurnEventRow.turn_no >= from_turn_no,
                       TurnEventRow.kind.in_(tuple(kinds)))
                .order_by(TurnEventRow.seq.asc())
            ).all()
            return [
                TurnEvent(
                    id=r.id, session_id=r.session_id, turn_no=r.turn_no, seq=r.seq,
                    kind=r.kind, tool=r.tool, text=r.text, payload=r.payload,
                    msg_uuid=r.msg_uuid, absorbed_uuids=r.absorbed_uuids,
                    outbound_id=r.outbound_id, created_at=r.created_at,
                )
                for r in rows
            ]


class _BoundRecorder:
    """TurnRecorder 协议实现:有状态,一次 run 一个;失败安全(落账不炸主流程)。

    P1-7 批量缓冲:中间事件先积内存,阈值(20)或终态(prompt/result)
    即刷——逐事件「SELECT max + INSERT + commit」的 fsync 在 CC 高速
    输出时碎化卡顿事件循环。崩溃丢尾部缓冲的代价已接受(批次三 D3)。
    """

    _FLUSH_AT = 20
    # 叙述类即时落(prompt/start/result/error 关键;text/thinking 低频高可见);
    # 即时落会清空整个缓冲(顺带带走累积的工具事件)。
    # 工具类(tool_use/tool_result)高频且 payload 重,只走批量。
    # start 即时落:它是界面「排队中 → 执行中」的翻转依据,进缓冲就要多等
    # 一整批(最多 20 条事件)才翻,排队又会被当成执行中。
    _KINDS_NOW = frozenset({"prompt", "start", "result", "error", "text", "thinking"})

    def __init__(self, store: SqliteTurnEventStore, session_id: int) -> None:
        self._store, self._session = store, session_id
        self._turn = 0
        self._buf: list[dict] = []

    def begin(self) -> int:
        """开轮(recorder 已绑定会话,无参);失败安全,返回轮号(失败为 0)。

        与 append/bind_outbound 的契约一致(落账失败不炸主流程):开不了轮
        就整轮不落账——_turn 归零后 append 全部跳过,宁缺毋假,也绝不混入旧轮。
        """
        self.flush()  # 上轮遗留清盘,防混轮
        try:
            self._turn = self._store.begin_turn(self._session)
        except Exception:
            logging.getLogger(__name__).warning(
                "turn_event begin failed", exc_info=True)
            self._turn = 0
        return self._turn

    def append(
        self, *, kind: str, tool: str = "", text: str = "", payload: str = "",
        msg_uuid: str | None = None, absorbed_uuids: str | None = None,
    ) -> None:
        if not self._turn:
            return  # 未 begin(异常路径):宁缺毋假
        self._buf.append(dict(kind=kind, tool=tool, text=text, payload=payload,
                              msg_uuid=msg_uuid, absorbed_uuids=absorbed_uuids,
                              trace=cur_trace()))
        if kind in self._KINDS_NOW or len(self._buf) >= self._FLUSH_AT:
            self.flush()

    def flush(self) -> None:
        """缓冲清盘:一批一个事务、一次 max(seq) 查询。失败安全。"""
        if not self._turn or not self._buf:
            return
        rows, self._buf = self._buf, []
        _quietly("turn_event flush",
                 lambda: self._store.append_many(self._session, self._turn, rows))

    def bind_outbound(self, outbound_id: int) -> None:
        if not self._turn:
            return
        self.flush()  # 回执绑定前清盘:视图可见性边界(轮答复已发出)
        _quietly("turn_event bind",
                 lambda: self._store.bind_outbound(self._session, self._turn, outbound_id))


def _quietly(label: str, fn, *args, **kwargs) -> None:
    """失败安全包装:事件落账出错只记日志,绝不阻断任务执行。"""
    try:
        fn(*args, **kwargs)
    except Exception:
        logging.getLogger(__name__).warning("%s failed", label, exc_info=True)
