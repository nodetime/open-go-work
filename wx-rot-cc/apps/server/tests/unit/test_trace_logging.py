"""trace_id 与 jsonl 双写(T1):生成/穿透/格式/双落盘。

契约:纯 ASGI 中间件 set contextvar(端点同任务链可见);json 单行
可解析;文件与 console 双写同一 trace;domain 零感知。
"""
import json
import logging

from fastapi import FastAPI
from fastapi.testclient import TestClient

import tracectx as tl


def test_gen_trace_前缀_长度_时序():
    a, b = tl.gen_trace(), tl.gen_trace()
    assert a.startswith("trc_") and len(a) == 4 + 22
    assert a != b
    assert a[4:16] <= b[4:16]  # 毫秒时间戳前缀:同毫秒内随机,前缀单调不减


def test_中间件_无头自生成_响应头回写():
    app = FastAPI()
    app.add_middleware(tl.TraceMiddleware)

    @app.get("/t")
    def t():
        return {"trace": tl.cur_trace()}

    c = TestClient(app)
    r = c.get("/t")
    tr = r.headers["X-Request-ID"]
    assert tr.startswith("trc_") and r.json()["trace"] == tr


def test_中间件_外带头透传不换():
    app = FastAPI()
    app.add_middleware(tl.TraceMiddleware)

    @app.get("/t")
    def t():
        return {"trace": tl.cur_trace()}

    r = TestClient(app).get("/t", headers={"X-Request-ID": "trc_given_by_gw"})
    assert r.headers["X-Request-ID"] == "trc_given_by_gw"
    assert r.json()["trace"] == "trc_given_by_gw"


def test_json格式器_单行可解析_带trace字段():
    tl.set_trace("trc_unit_test")
    fmt = tl.JsonFormatter()
    rec = logging.LogRecord("infra.x", logging.INFO, __file__, 1, "做了件事 %s", ("x",), None)
    d = json.loads(fmt.format(rec))
    assert d["msg"] == "做了件事 x" and d["trace"] == "trc_unit_test"
    assert {"ts", "lvl", "lg"} <= set(d)


def test_双写_文件与console同一trace(tmp_path, capsys):
    tl.setup_logging(level="INFO", log_file=tmp_path / "app.jsonl")
    tl.set_trace("trc_dualwrite")
    logging.getLogger("t.dual").info("双写验证")
    for h in logging.getLogger().handlers:
        h.flush()
    line = (tmp_path / "app.jsonl").read_text(encoding="utf-8").strip().splitlines()[-1]
    assert json.loads(line)["trace"] == "trc_dualwrite"
    captured = capsys.readouterr()
    assert any("trc_dualwrite" in ln for ln in captured.out.splitlines())


def test_文件开关关闭时只有console(tmp_path):
    tl.setup_logging(level="INFO", log_file=None)
    assert not any(type(h).__name__ == "TimedRotatingFileHandler"
                   for h in logging.getLogger().handlers)


def test_中间件自打access行带trace():
    """直挂 handler 断言:与 capsys 流绑定解耦,不受套件顺序污染。"""
    import logging as _lg
    app = FastAPI()
    app.add_middleware(tl.TraceMiddleware)

    @app.get("/t")
    def t():
        return {"ok": True}

    records: list = []

    class _Cap(_lg.Handler):
        def emit(self, r):
            records.append(r)

    h = _Cap()
    h.setFormatter(tl.JsonFormatter())
    lg = _lg.getLogger("http.access")
    lg.disabled = False  # 免疫他测的 dictConfig(disable_existing_loggers)
    lg.setLevel(_lg.INFO)
    lg.propagate = True
    lg.addHandler(h)
    try:
        TestClient(app).get("/t")
    finally:
        lg.removeHandler(h)
    assert records, "中间件应打 access 行"
    d = json.loads(h.format(records[0]))
    assert d["trace"].startswith("trc_") and "/t" in d["msg"] and "200" in d["msg"]
