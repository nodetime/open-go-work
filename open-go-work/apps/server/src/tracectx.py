"""TraceID 上下文与 jsonl 双写日志(T1,方案见 deliver/traceid-logging-plan)。

纯 ASGI 中间件 set contextvar(端点同任务链可见,不经 BaseHTTPMiddleware
的任务复制语义);Filter 从 contextvar 注入每条日志;Formatter 出单行
jsonl;Handler 双写 console(物理机→journald / 容器→收集器)与按天切
文件。domain 零感知:本模块属 infrastructure,set/get 只发生在
api/application/infrastructure(DDD 红线不动)。
"""
from __future__ import annotations

import json
import logging
import logging.handlers
import secrets
import sys
import time
from contextvars import ContextVar
from datetime import UTC, datetime
from pathlib import Path

from config import Settings

_access_log = logging.getLogger("http.access")

# B039:ContextVar 可变默认是共享面——None 哨兵,取值方一律 .get({})
_ctx: ContextVar[dict] = ContextVar("open-go-work_trace")  # 无默认:取值方一律 .get({}) 显式给空字典


def gen_trace() -> str:
    """trc_ + 22 位:12 位毫秒时间戳(字典序即时间序,grep 友好)+ 10 位随机。"""
    return f"trc_{int(time.time() * 1000):012x}{secrets.token_hex(5)}"


def set_trace(trace: str) -> None:
    _ctx.set({**_ctx.get({}), "trace": trace})


def cur_trace() -> str:
    return _ctx.get({}).get("trace", "")


def set_fields(**kw) -> None:
    _ctx.set({**_ctx.get({}), **kw})


def trace_short() -> str:
    """报障短码:trc_ 后 8 位(进 ❌ 回执文案,微信里复制即查)。"""
    tr = cur_trace()
    return tr[4:12] if tr.startswith("trc_") and len(tr) >= 12 else ""


def snapshot() -> dict:
    return dict(_ctx.get({}))


class TraceMiddleware:
    """纯 ASGI:外带 X-Request-ID 透传,否则自生成;响应头回写。"""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        trace = ""
        for k, v in scope.get("headers", []):
            if k.decode("latin1").lower() == "x-request-id":
                trace = v.decode("latin1")[:64]
                break
        if not trace:
            trace = gen_trace()
        token = _ctx.set({"trace": trace})
        status = 0
        t0 = time.monotonic()

        async def send_wrapper(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                message.setdefault("headers", []).append(
                    (b"x-request-id", trace.encode("latin1")))
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            # access 行由中间件自打(同任务上下文,trace 必带;uvicorn 原生
            # access 在协议层回调,contextvar 不可见——logcfg 中已关)
            _access_log.info(
                "%s %s -> %d %.1fms",
                scope.get("method", "?"), scope.get("path", "?"),
                status, (time.monotonic() - t0) * 1000)
            _ctx.reset(token)


class TraceFilter(logging.Filter):
    """contextvar → LogRecord(trace/sess/turn),每条日志自动携带。"""

    def filter(self, record: logging.LogRecord) -> bool:
        snap = snapshot()
        record.trace = snap.get("trace", "")
        record.sess = snap.get("sess", "")
        record.turn = snap.get("turn", "")
        return True


class JsonFormatter(logging.Formatter):
    """单行 jsonl:ts/lvl/lg/trace/sess/turn/event/msg。payload 截断防日志膨胀。"""

    _MSG_CAP = 2000

    def format(self, record: logging.LogRecord) -> str:
        msg = record.getMessage()
        if len(msg) > self._MSG_CAP:
            msg = msg[: self._MSG_CAP] + "…(截断)"
        snap = snapshot()  # 兜底:不经 handler/filter 的直接 format 也能取上下文
        d = {
            "ts": datetime.now(UTC).isoformat(timespec="milliseconds"),
            "lvl": record.levelname,
            "lg": record.name,
            "trace": getattr(record, "trace", "") or snap.get("trace", ""),
            "sess": getattr(record, "sess", "") or snap.get("sess", ""),
            "turn": getattr(record, "turn", "") or snap.get("turn", ""),
            "msg": msg,
        }
        if getattr(record, "event", None):
            d["event"] = getattr(record, "event")  # noqa: B009  # LogRecord 动态属性,mypy 不认直取
        if record.exc_info:
            d["exc"] = self.formatException(record.exc_info)[:800]
        return json.dumps(d, ensure_ascii=False)


def setup_logging(*, level: str = "INFO", log_file: Path | None = None,
                  retain_days: int = 14) -> None:
    """双写装配:console + 按天切文件(可关)。幂等:重复调用先清根。"""
    root = logging.getLogger()
    for h in list(root.handlers):
        root.removeHandler(h)
    root.setLevel(level.upper())

    fmt = JsonFormatter()
    console = logging.StreamHandler(sys.stdout)  # 物理机→journald / 容器→stdout 收集器
    console.setFormatter(fmt)
    console.addFilter(TraceFilter())
    root.addHandler(console)

    if log_file is not None:
        Path(log_file).parent.mkdir(parents=True, exist_ok=True)
        fh = logging.handlers.TimedRotatingFileHandler(
            str(log_file), when="midnight", backupCount=retain_days,
            utc=True, encoding="utf-8")
        fh.setFormatter(fmt)
        fh.addFilter(TraceFilter())
        root.addHandler(fh)


def setup_from_settings(s: Settings) -> None:
    """config 两级驱动的装配入口(main.py 组装根调用)。"""
    setup_logging(
        level=s.log_level,
        log_file=(Path(s.db_path).parent / "logs" / "app.jsonl") if s.log_file else None,
        retain_days=s.log_retain_days,
    )
