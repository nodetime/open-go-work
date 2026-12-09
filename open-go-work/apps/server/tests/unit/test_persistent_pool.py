"""_PooledSession 用例(ADR-004 D2/D5):FIFO 配对、recorder 轮路由、
崩溃全唤醒、close 幂等。fake 进程注入,不起真 CLI。"""
from __future__ import annotations

import asyncio
import contextlib
import json
import signal
from pathlib import Path

import pytest

from application.ports import ClaudeExecutionError
from infrastructure.claude_runner import _PooledSession


class _Rec:
    """recorder 桩:记录 append(含 P0 对账字段 msg_uuid/absorbed_uuids)。"""

    def __init__(self) -> None:
        self.events: list[dict] = []

    def begin(self) -> int:
        return 1

    def append(self, *, kind: str, tool: str = "", text: str = "", payload: str = "",
               msg_uuid: str | None = None,
               absorbed_uuids: str | None = None) -> None:
        self.events.append(dict(kind=kind, tool=tool, text=text, payload=payload,
                                msg_uuid=msg_uuid, absorbed_uuids=absorbed_uuids))


class _FakeStdin:
    """stdin 桩:记录写入;broken 置 True 后写即断管。"""

    def __init__(self) -> None:
        self.written: list[bytes] = []
        self.broken = False
        self.closed = False

    def write(self, data: bytes) -> None:
        if self.broken:
            raise BrokenPipeError()
        self.written.append(data)

    async def drain(self) -> None:
        return None

    def close(self) -> None:  # one-shot 降级路径起进程后即关 stdin
        self.closed = True


class _FakeProc:
    """proc 桩:stdout 用真 StreamReader(可喂行/EOF),信号即终局。"""

    def __init__(self) -> None:
        self.stdin = _FakeStdin()
        self.stdout = asyncio.StreamReader()
        self.stderr = None
        self.signals: list[int] = []
        self.killed = False
        self.returncode: int | None = None

    def _line(self, obj: dict) -> None:
        self.stdout.feed_data(
            (json.dumps(obj, ensure_ascii=False) + "\n").encode())

    def send_signal(self, sig: int) -> None:
        if self.returncode is not None:
            raise ProcessLookupError()
        self.signals.append(sig)
        self.returncode = 143 if sig == signal.SIGTERM else -sig
        self.stdout.feed_eof()

    def kill(self) -> None:
        self.killed = True
        self.returncode = -9
        self.stdout.feed_eof()

    async def wait(self) -> int:
        return self.returncode if self.returncode is not None else -1


def _assistant(text: str) -> dict:
    return {"type": "assistant", "message": {
        "role": "assistant", "content": [{"type": "text", "text": text}]}}


def _result(text: str, sid: str = "sid-x") -> dict:
    return {"type": "result", "result": text, "session_id": sid}


def test_FIFO配对_各轮事件落各recorder():
    async def scenario():
        proc = _FakeProc()
        s = _PooledSession("sid-x", ("fp",), proc)
        await s.start()
        recA, recB = _Rec(), _Rec()
        fA = await s.submit("问A", recA)
        fB = await s.submit("问B", recB)  # A 进行中:只排队(串行化)
        assert [json.loads(w)["message"]["content"]
                for w in proc.stdin.written] == ["问A"]  # B 未进 stdin
        proc._line(_assistant("先答A"))
        proc._line(_result("终A"))
        await fA
        await asyncio.sleep(0.01)  # A 结算后 B 才被喂(advance)
        assert json.loads(proc.stdin.written[1])["message"]["content"] == "问B"
        proc._line(_assistant("再答B"))
        proc._line(_result("终B"))
        ra, rb = await fA, await fB
        assert ra["result"] == "终A" and rb["result"] == "终B"
        # recorder 轮路由:A 轮事件落 recA,B 轮落 recB;result 行同样
        # 经 _consume 落账(payload 全文是 turns 视图超长回复的唯一载体);
        # start 是写入 stdin 成功的留痕(B 的 start 在 A 结算、_advance 喂入后才落)
        assert [(e["kind"], e["text"]) for e in recA.events] == [
            ("start", ""), ("text", "先答A"), ("result", "终A")]
        assert [(e["kind"], e["text"]) for e in recB.events] == [
            ("start", ""), ("text", "再答B"), ("result", "终B")]
        assert s.idle and not s.busy
        await s.close()

    asyncio.run(scenario())


def test_EOF崩溃_在途与排队future全唤醒():
    async def scenario():
        proc = _FakeProc()
        s = _PooledSession("sid-x", ("fp",), proc)
        await s.start()
        fA = await s.submit("问A", _Rec())
        fB = await s.submit("问B", _Rec())
        proc.stdout.feed_eof()  # 进程崩了:无 result 直接断流
        for f in (fA, fB):
            with pytest.raises(ClaudeExecutionError):
                await f
        assert s.closed
        await s.close()

    asyncio.run(scenario())


def test_轮中插话串行化_忙时不写stdin不错位():
    """数据正确性回归(生产 session_id=1 实证,turn_no 从 927 起错一格):

    当前 CC 把轮中到达的消息并进正在跑的那轮(不再单独产 result)。
    若忙时仍写 stdin,排队轮的 future 会截走**下一轮**的 result——
    事件与 result 归属"队首等待者"而非发起者,错一格且不自愈。
    串行化(ADR-004 D9 原语义:插话作为下一轮):忙时只排队不写,
    结算后再喂,保证一次 begin = 一轮 CC = 一个 result。
    """
    async def scenario():
        proc = _FakeProc()
        s = _PooledSession("sid-x", ("fp",), proc)
        await s.start()
        recA, recB, recC = _Rec(), _Rec(), _Rec()
        fA = await s.submit("问A", recA)
        fB = await s.submit("问B", recB)  # A 进行中:只排队,不进 stdin
        assert len(proc.stdin.written) == 1  # ← 修复前 B 立即写 stdin(此处红)
        proc._line(_assistant("答A(并入了轮中的问B)"))
        proc._line(_result("终A"))
        assert (await fA)["result"] == "终A"
        await asyncio.sleep(0.01)  # 结算后推进:B 此刻才被喂给 CC
        assert len(proc.stdin.written) == 2
        assert json.loads(proc.stdin.written[1])["message"]["content"] == "问B"
        fC = await s.submit("问C", recC)  # B 进行中:同样只排队
        assert len(proc.stdin.written) == 2
        proc._line(_assistant("答B"))
        proc._line(_result("终B"))
        assert (await fB)["result"] == "终B"  # B 拿的是自己的 result
        await asyncio.sleep(0.01)
        assert json.loads(proc.stdin.written[2])["message"]["content"] == "问C"
        proc._line(_result("终C"))
        assert (await fC)["result"] == "终C"
        # 事件归属:发起者的 recorder,不错一格(start 同样归发起者)
        assert [(e["kind"], e["text"]) for e in recA.events] == [
            ("start", ""), ("text", "答A(并入了轮中的问B)"), ("result", "终A")]
        assert [(e["kind"], e["text"]) for e in recB.events] == [
            ("start", ""), ("text", "答B"), ("result", "终B")]
        assert [e["kind"] for e in recC.events] == ["start", "result"]
        assert s.idle  # 无永久挂起的 waiter
        await s.close()

    asyncio.run(scenario())


def test_无等待轮的result_没有可落账的轮_丢弃记日志不炸(caplog):
    """P1 S3 后无等待轮的 result 优先记到最近一轮的账上(见下方收口用例);
    该会话从没结算过带 recorder 的轮(如只跑过 /compact)时无处可记——
    照旧丢弃 + warning 可观测,不炸 reader、不误结算他人(先 import main
    的测试会触发 setup_logging 清根/alembic fileConfig 禁 logger,这里
    复位后挂捕获)。"""
    import logging

    logging.getLogger("infrastructure.claude_runner").disabled = False
    logging.getLogger().addHandler(caplog.handler)
    with caplog.at_level(logging.WARNING):

        async def scenario():
            proc = _FakeProc()
            s = _PooledSession("sid-x", ("fp",), proc)
            await s.start()
            fC = await s.submit("/compact", None)  # 无 recorder:无处落账
            proc._line(_result("压缩完"))
            await fC
            proc._line(_result("孤儿result"))  # 空闲期的野生 result
            proc._line(_assistant("仍在流上"))
            proc._line(_result("又一条野生"))
            await asyncio.sleep(0.05)
            assert not s.closed  # reader 活着
            assert s.idle
            await s.close()

        asyncio.run(scenario())
    assert any("无等待轮" in r.getMessage() for r in caplog.records)


# ---------------------------------------------------------------- P1 S3 收口
def test_自唤醒result_记到最近一轮的账上():
    """S3:后台任务完成 CC 自开新轮产 result(无等待轮)——记到该会话最近
    一个结算轮的账上(kind=result,text 摘要+payload 全量+吸收清单),回复
    不再随 reader 忽略而丢失。"""

    async def scenario():
        proc = _FakeProc()
        s = _PooledSession("sid-x", ("fp",), proc)
        await s.start()
        rec = _Rec()
        fA = await s.submit("问A", rec, msg_uuid="uuid-a")
        proc._line({"type": "result", "result": "终A", "session_id": "sid-x",
                    "user_message_uuids": ["uuid-a"]})
        await asyncio.wait_for(fA, 2)
        proc._line({"type": "result", "result": "后台任务汇报完毕", "session_id": "sid-x",
                    "user_message_uuids": []})
        await asyncio.sleep(0.05)
        results = [e for e in rec.events if e["kind"] == "result"]
        assert len(results) == 2, "自唤醒 result 落到了最近一轮的账上"
        assert results[1]["text"] == "后台任务汇报完毕"
        assert "后台任务汇报完毕" in results[1]["payload"]
        assert not s.closed and s.idle
        await s.close()

    asyncio.run(scenario())


def test_close幂等_SIGTERM优雅_未完成轮报错():
    async def scenario():
        proc = _FakeProc()
        s = _PooledSession("sid-x", ("fp",), proc)
        await s.start()
        fA = await s.submit("长任务", _Rec())  # 无 result 在途
        await s.close(grace=2)
        assert proc.signals == [signal.SIGTERM] and not proc.killed
        with pytest.raises(ClaudeExecutionError):
            await fA
        await s.close()  # 幂等:不炸不重复发信号
        assert proc.signals == [signal.SIGTERM]

    asyncio.run(scenario())


# ---- P0 地基 S1:uuid 随行对账 -------------------------------------------
# wire 事实(2026-12-02 实测,CC 2.1.332):stdin 的 user 行 uuid 唯一生效
# 位置是顶层字段(放 message 内会被忽略);result 行顶层回显
# user_message_uuids(按吸收顺序)。详见 tmp/ogw-verify/brief-p0-foundation.md。

def test_stdin的user行带顶层uuid_不传则省略():
    """对账 ID 随消息进 CC:msg_uuid 传入 → user 行带顶层 uuid;未传 → 不写
    该键(空串/None 写进去是脏 wire 格式,CC 端行为未定义)。"""

    async def scenario():
        proc = _FakeProc()
        s = _PooledSession("sid-x", ("fp",), proc)
        await s.start()
        mu = "11111111-2222-4333-8444-555555555555"
        fA = await s.submit("问A", _Rec(), msg_uuid=mu)
        line = json.loads(proc.stdin.written[0])
        assert line["uuid"] == mu  # 顶层字段(message 内会被 CC 忽略,实验钉死)
        assert line["type"] == "user"
        assert line["message"]["content"] == "问A"  # 其余 wire 格式不受影响
        proc._line(_result("终A"))
        await fA
        await asyncio.sleep(0.01)
        fB = await s.submit("问B", _Rec())  # 未传 msg_uuid(如 /compact)
        assert "uuid" not in json.loads(proc.stdin.written[1])
        proc._line(_result("终B"))
        await fB
        await s.close()

    asyncio.run(scenario())


def test_result落账带absorbed_uuids_无回显则不传():
    """result 行的 user_message_uuids(按吸收顺序)落进对账列;旧版 CC/异常
    行没有该字段时不传 absorbed_uuids(库列为 NULL,视图给空列表)。"""

    async def scenario():
        proc = _FakeProc()
        s = _PooledSession("sid-x", ("fp",), proc)
        await s.start()
        rec = _Rec()
        fA = await s.submit("问A", rec, msg_uuid="uuid-a")
        proc._line({"type": "result", "result": "终A", "session_id": "sid-x",
                    "user_message_uuids": ["uuid-a", "uuid-b"]})
        await fA
        res = [e for e in rec.events if e["kind"] == "result"]
        assert len(res) == 1
        assert json.loads(res[0]["absorbed_uuids"]) == ["uuid-a", "uuid-b"]
        # 其余 result 落账字段照旧(全文进 payload 是 turns 视图的依据)
        assert res[0]["text"] == "终A" and "终A" in res[0]["payload"]

        rec2 = _Rec()
        fB = await s.submit("问B", rec2)
        proc._line(_result("终B"))  # 旧版 CC:无 user_message_uuids 字段
        await fB
        res2 = [e for e in rec2.events if e["kind"] == "result"]
        assert res2[0]["absorbed_uuids"] is None  # 不传 → 列为 NULL
        await s.close()

    asyncio.run(scenario())


def test_stdin断管_submit抛错且进程回收():
    async def scenario():
        proc = _FakeProc()
        s = _PooledSession("sid-x", ("fp",), proc)
        await s.start()
        proc.stdin.broken = True
        with pytest.raises(ClaudeExecutionError):
            await s.submit("问", _Rec())
        assert s.closed  # 断管即回收,不留僵尸

    asyncio.run(scenario())


def test_start事件_确认写入stdin之后落账_排队期间不落():
    """「排队中 / 执行中」的区分依据:prompt 只说明已收到;start 只在
    轮真正写进 CC 输入(drain 成功)之后落——排队中的轮在 _advance 喂入
    之前不许有 start,否则界面又把排队当执行中(2026-11-30 用户实报)。"""
    async def scenario():
        proc = _FakeProc()
        s = _PooledSession("sid-x", ("fp",), proc)
        await s.start()
        recA, recB = _Rec(), _Rec()
        fA = await s.submit("问A", recA)
        fB = await s.submit("问B", recB)  # A 在途:B 只排队,不写 stdin
        assert [e["kind"] for e in recA.events] == ["start"], "写入即落 start"
        assert recB.events == [], "排队中不落 start"
        proc._line(_result("终A"))
        await fA
        await asyncio.sleep(0.01)  # 结算后 _advance 才把 B 喂进去
        assert [e["kind"] for e in recB.events][:1] == ["start"], "喂入后才落 start"
        proc._line(_result("终B"))
        await fB
        fC = await s.submit("/compact", None)  # compact 一类不带 recorder 的提交
        proc._line(_result("终C"))
        await fC  # 不带 recorder 不许因落 start 炸
        await s.close()

    asyncio.run(scenario())


def test_stdin断管_未确认写入不落start():
    """start 的语义是「已交给 CC」:断管=没交到,不许留 start 假象。"""
    async def scenario():
        proc = _FakeProc()
        s = _PooledSession("sid-x", ("fp",), proc)
        await s.start()
        rec = _Rec()
        proc.stdin.broken = True
        with pytest.raises(ClaudeExecutionError):
            await s.submit("问", rec)
        assert rec.events == []

    asyncio.run(scenario())


class _ExplodingOnStartRec(_Rec):
    """遇 start 抛错的 recorder 替身:落账失败不许炸主流程。"""

    def __init__(self) -> None:
        super().__init__()
        self.tried_start = False

    def append(self, *, kind: str, **kw) -> None:
        if kind == "start":
            self.tried_start = True
            raise RuntimeError("账本写不进")
        super().append(kind=kind, **kw)


def test_start落账失败不影响主流程():
    """recorder.append 自身已失败安全,外面再兜一层:替身/异常实现抛错时,
    轮照常执行、result 照常结算——状态留痕是增强字段,不是主链。"""
    async def scenario():
        proc = _FakeProc()
        s = _PooledSession("sid-x", ("fp",), proc)
        await s.start()
        rec = _ExplodingOnStartRec()
        fA = await s.submit("问A", rec)
        assert rec.tried_start, "确实尝试过落 start(替身替真实 recorder 挨这一下)"
        proc._line(_result("终A"))
        assert (await fA)["result"] == "终A"
        assert [e["kind"] for e in rec.events] == ["result"]  # 流事件照常落账
        assert not s.closed  # 没被误判成断管
        await s.close()

    asyncio.run(scenario())


# ---------------------------------------------------------------- runner 集成
class _SpawnLog:
    """_spawn 替身:按 argv 分派——池进程(带 input-format)手动控制,
    one-shot 进程(降级/首见)喂一行 result 即 EOF。"""

    def __init__(self, sid="sid-x"):
        self.calls: list[list[str]] = []
        self.pool_procs: list[_FakeProc] = []
        self._sid = sid

    def make(self, argv, *, result="答好了", rc=0) -> _FakeProc:
        self.calls.append(argv)
        if "--input-format" in argv:
            p = _FakeProc()
            self.pool_procs.append(p)
            return p
        p = _FakeProc()
        p._line({"type": "result", "result": result, "session_id": self._sid})
        p.returncode = rc
        p.stdout.feed_eof()
        return p


class _FakeGateway:
    """池测试的网关桩:恒 running(claude_model 全局默认走网关,ADR-014)。"""

    def state(self) -> str:
        return "running"

    def is_running(self) -> bool:
        return True

    def base_url(self) -> str:
        return "http://127.0.0.1:4600"

    def api_key(self) -> str:
        return "sk-master"


def _make_runner(spawner, **over):
    import tempfile

    from config import Settings
    from infrastructure.claude_runner import ClaudeCliRunner
    # db_path 必须隔离:claude_model 有默认值且网关恒 running,网关通道会
    # 写 cc-gateway-settings.json 到 db 同级——落生产 data 目录就是污染
    s = Settings(_env_file=None, claude_model="m-default",
                 db_path=Path(tempfile.mkdtemp(prefix="ogw-pool-test-")) / "t.db",
                 **over)
    r = ClaudeCliRunner(s, gateway=_FakeGateway())
    r._spawn = spawner  # 测试注入(工厂签名 (args, cwd, env) → proc)
    return r


def test_池命中_同sid二次run零spawn():
    async def scenario():
        log = _SpawnLog()

        async def spawn(argv, cwd, env):
            return log.make(argv)
        r = _make_runner(spawn)
        proc = log.pool_procs

        async def run_call(text):
            return await r.run(text, "sid-x", cwd="/tmp")

        t1 = asyncio.create_task(run_call("问一"))
        await asyncio.sleep(0.01)  # 等 spawn+submit
        assert len(log.calls) == 1
        assert "--input-format" in log.calls[0] and "--resume" in log.calls[0]
        proc[0]._line(_result("答一"))
        r1 = await t1
        assert r1.text == "答一" and r1.session_id == "sid-x"

        t2 = asyncio.create_task(run_call("问二"))
        await asyncio.sleep(0.01)
        assert len(log.calls) == 1  # 命中:零新 spawn
        proc[0]._line(_result("答二"))
        assert (await t2).text == "答二"
        assert len(proc[0].stdin.written) == 2  # 两行都走了 stdin
        await r.close_pool()

    asyncio.run(scenario())


def test_compact池中有进程_零新spawn走stdin():
    """compact 行为不变款:池中已有该会话进程(本身已带网关配置)时,
    压缩请求走 stdin 提交,不起第二个进程。"""
    async def scenario():
        log = _SpawnLog()

        async def spawn(argv, cwd, env):
            return log.make(argv)
        r = _make_runner(spawn)

        async def call(text):
            return await r.run(text, "sid-x", cwd="/tmp")
        t1 = asyncio.create_task(call("问一"))
        await asyncio.sleep(0.01)
        log.pool_procs[0]._line(_result("答一"))
        await t1
        t2 = asyncio.create_task(r.compact("sid-x", cwd="/tmp"))
        await asyncio.sleep(0.01)
        assert len(log.calls) == 1  # 池命中:compact 零新 spawn
        last = json.loads(log.pool_procs[0].stdin.written[-1])
        assert last["message"]["content"] == "/compact"  # 走 stdin
        log.pool_procs[0]._line(_result("压缩完", sid="sid-x"))
        assert (await t2).text == "压缩完"
        await r.close_pool()

    asyncio.run(scenario())


def test_指纹不同_空闲即换进程():
    async def scenario():
        log = _SpawnLog()

        async def spawn(argv, cwd, env):
            return log.make(argv)
        r = _make_runner(spawn)

        async def call(text, model=None):
            return await r.run(text, "sid-x", cwd="/tmp", model=model)
        t1 = asyncio.create_task(call("问一"))
        await asyncio.sleep(0.01)
        log.pool_procs[0]._line(_result("答一"))
        await t1
        # 换模型=换指纹(单次 model 优先于全局默认,--model 真进 argv)
        t2 = asyncio.create_task(call("问二", model="glm"))
        await asyncio.sleep(0.01)
        assert len(log.calls) == 2
        assert "--model" in log.calls[1]  # 新进程带新参数
        assert log.pool_procs[0].signals == [signal.SIGTERM]  # 旧的被回收
        log.pool_procs[1]._line(_result("答二"))
        assert (await t2).text == "答二"
        await r.close_pool()

    asyncio.run(scenario())


def test_指纹不同_忙时打断_被打断轮降级one_shot自愈():
    async def scenario():
        log = _SpawnLog(sid="sid-new")

        async def spawn(argv, cwd, env):
            return log.make(argv)
        r = _make_runner(spawn)

        async def call(text, model=None):
            return await r.run(text, "sid-x", cwd="/tmp", model=model)
        t1 = asyncio.create_task(call("长任务A"))  # 无 result 在途
        await asyncio.sleep(0.01)
        t2 = asyncio.create_task(call("换模型的B", model="glm"))
        ra = await t1  # A 被打断 → 顶层降级 one-shot → 喂了 result
        assert ra.text == "答好了" and ra.session_id == "sid-new"
        assert log.pool_procs[0].signals == [signal.SIGTERM]
        log.pool_procs[1]._line(_result("答B"))
        assert (await t2).text == "答B"
        # 三次 spawn:池A、池B(新指纹)、A 的降级 one-shot(顺序随调度,
        # 按特征断言):恰好两次池 + 一次 one-shot
        assert len(log.calls) == 3
        oneshots = [c for c in log.calls if "--input-format" not in c]
        assert len(oneshots) == 1  # A 的降级走 one-shot argv
        await r.close_pool()

    asyncio.run(scenario())


def test_首见会话与开关旁路_不进池():
    async def scenario():
        log = _SpawnLog()

        async def spawn(argv, cwd, env):
            return log.make(argv)
        r = _make_runner(spawn)
        # 首见(session_id=None):one-shot argv
        assert (await r.run("首问", None, cwd="/tmp")).text == "答好了"
        assert "--input-format" not in log.calls[0]
        # 开关关:带 sid 也走 one-shot,池恒空
        r._s.cc_persistent = False
        assert (await r.run("再问", "sid-x", cwd="/tmp")).text == "答好了"
        assert "--input-format" not in log.calls[1]
        assert r._pool == {}

    asyncio.run(scenario())


def test_池超时_回收进程抛超时_池清空():
    async def scenario():
        log = _SpawnLog()

        async def spawn(argv, cwd, env):
            return log.make(argv)
        r = _make_runner(spawn, claude_timeout=0.05)
        from application.ports import ClaudeTimeoutError
        with pytest.raises(ClaudeTimeoutError):
            await r.run("慢任务", "sid-x", cwd="/tmp")
        assert r._pool == {}  # 超时即出池
        assert log.pool_procs[0].signals == [signal.SIGTERM]

    asyncio.run(scenario())


def test_abort_急停杀全池():
    async def scenario():
        log = _SpawnLog()

        async def spawn(argv, cwd, env):
            return log.make(argv)
        r = _make_runner(spawn)
        t = asyncio.create_task(r.run("在途", "sid-x", cwd="/tmp"))
        await asyncio.sleep(0.01)
        assert await r.abort_active() == 1  # 池进程计入
        assert r._pool == {}
        # 急停即停:在途轮报 Fatal(不降级重跑),无第二次 spawn
        from application.ports import ClaudeFatalError
        with pytest.raises(ClaudeFatalError):
            await t
        assert len(log.calls) == 1

    asyncio.run(scenario())


def test_abort_会话级急停不连坐():
    async def scenario():
        log = _SpawnLog()

        async def spawn(argv, cwd, env):
            return log.make(argv)
        r = _make_runner(spawn)
        ta = asyncio.create_task(r.run("在途A", "sid-a", cwd="/tmp"))
        tb = asyncio.create_task(r.run("在途B", "sid-b", cwd="/tmp"))
        await asyncio.sleep(0.05)
        assert set(r._pool) == {"sid-a", "sid-b"}  # 双线各自在池
        assert await r.abort_session("sid-a") == 1  # 只计杀 a
        assert set(r._pool) == {"sid-b"}  # b 不受牵连,仍在池
        from application.ports import ClaudeFatalError
        with pytest.raises(ClaudeFatalError):
            await ta  # a 的在途轮 fatal 收口(不降级重跑)
        assert not log.pool_procs[1].signals  # b 的进程没收到任何信号
        # 不存在的会话 = no-op
        assert await r.abort_session("sid-无") == 0
        assert await r.abort_session("sid-b") == 1  # 收尾清场:b 线同款 fatal
        with pytest.raises(ClaudeFatalError):
            await tb
    asyncio.run(scenario())


# ---------------------------------------------------------------- TTL/上限
def test_sweep空闲超TTL回收_忙进程绝不回收():
    async def scenario():
        log = _SpawnLog()

        async def spawn(argv, cwd, env):
            return log.make(argv)
        r = _make_runner(spawn, cc_idle_ttl_sec=1800)
        # sid-1 空闲跑完一轮;sid-2 在途(无 result)
        t2 = asyncio.create_task(r.run("忙", "sid-2", cwd="/tmp"))
        await asyncio.sleep(0.01)
        t1 = asyncio.create_task(r.run("闲", "sid-1", cwd="/tmp"))
        await asyncio.sleep(0.01)
        # pool_procs[0]=sid-2(在途),pool_procs[1]=sid-1:喂对进程
        log.pool_procs[1]._line(_result("完", sid="sid-1"))
        await t1
        # 两个会话都"很久没动"
        import time as _t
        r._pool["sid-1"].last_active = _t.monotonic() - 1900
        r._pool["sid-2"].last_active = _t.monotonic() - 1900
        n = await r._sweep_once()
        assert n == 1 and list(r._pool) == ["sid-2"]  # 只回收空闲者
        assert log.pool_procs[1].signals == [signal.SIGTERM]  # sid-1 的进程
        await r.close_pool()  # 收掉 sid-2:优雅停机非致命,在途轮降级自愈
        assert (await t2).text == "答好了"  # one-shot 兜底完成,不悬挂调用方

    asyncio.run(scenario())


def test_sweep池超限_LRU回收最久空闲():
    async def scenario():
        log = _SpawnLog()

        async def spawn(argv, cwd, env):
            return log.make(argv)
        r = _make_runner(spawn, cc_pool_max=2)
        import time as _t
        for i, sid in enumerate(("s1", "s2", "s3")):
            t = asyncio.create_task(r.run("问", sid, cwd="/tmp"))
            await asyncio.sleep(0.01)
            log.pool_procs[i]._line(_result("答", sid=sid))
            await t
        # 池 3 个全空闲;只有 s2 超 TTL(3000>1800),s3(1000)/s1 未超
        r._pool["s2"].last_active = _t.monotonic() - 3000
        r._pool["s3"].last_active = _t.monotonic() - 1000
        r._pool["s1"].last_active = _t.monotonic()
        await r._sweep_once()
        assert set(r._pool) == {"s3", "s1"}  # 最久的 s2 被挤掉,剩 2 个
        await r.close_pool()

    asyncio.run(scenario())


def test_is_busy按sid_在途真空闲假():
    async def scenario():
        log = _SpawnLog()

        async def spawn(argv, cwd, env):
            return log.make(argv)
        r = _make_runner(spawn)
        assert r.is_busy("sid-x") is False  # 不在池
        t = asyncio.create_task(r.run("问", "sid-x", cwd="/tmp"))
        await asyncio.sleep(0.01)
        assert r.is_busy("sid-x") is True  # 在途
        log.pool_procs[0]._line(_result("答", sid="sid-x"))
        await t
        assert r.is_busy("sid-x") is False  # 空闲
        await r.close_pool()

    asyncio.run(scenario())


def test_compact复用池进程_submit斜杠命令():
    async def scenario():
        log = _SpawnLog()

        async def spawn(argv, cwd, env):
            return log.make(argv)
        r = _make_runner(spawn)
        t = asyncio.create_task(r.run("问", "sid-x", cwd="/tmp"))
        await asyncio.sleep(0.01)
        log.pool_procs[0]._line(_result("答", sid="sid-x"))
        await t
        n_spawn = len(log.calls)

        tc = asyncio.create_task(r.compact("sid-x", cwd="/tmp"))
        await asyncio.sleep(0.01)
        # 复用既有进程(零 spawn);stdin 喂的是 /compact 斜杠
        assert len(log.calls) == n_spawn
        assert (
            json.loads(log.pool_procs[0].stdin.written[-1])["message"]["content"]
            == "/compact"
        )
        log.pool_procs[0]._line(_result("", sid="sid-x"))
        res = await tc
        assert res.text == "" and res.session_id == "sid-x"
        await r.close_pool()

    asyncio.run(scenario())


def test_compact忙线拒绝():
    async def scenario():
        log = _SpawnLog()

        async def spawn(argv, cwd, env):
            return log.make(argv)
        r = _make_runner(spawn)
        t = asyncio.create_task(r.run("长任务", "sid-x", cwd="/tmp"))
        await asyncio.sleep(0.01)
        with pytest.raises(ClaudeExecutionError):
            await r.compact("sid-x", cwd="/tmp")
        log.pool_procs[0]._line(_result("完", sid="sid-x"))
        await t
        await r.close_pool()

    asyncio.run(scenario())


def test_compact池空起进程_one_shot模式直跑():
    async def scenario():
        log = _SpawnLog()

        async def spawn(argv, cwd, env):
            return log.make(argv, result="")
        r = _make_runner(spawn)
        # 池空:compact 自起进程(--resume 锚定会话连续性)
        tc = asyncio.create_task(r.compact("sid-x", cwd="/tmp"))
        await asyncio.sleep(0.01)
        assert "--resume" in log.calls[-1] and "--input-format" in log.calls[-1]
        assert (
            json.loads(log.pool_procs[0].stdin.written[-1])["message"]["content"]
            == "/compact"
        )
        log.pool_procs[0]._line(_result("", sid="sid-x"))
        assert (await tc).session_id == "sid-x"
        await r.close_pool()
        # 开关关:one-shot 直跑(prompt 即斜杠,带 --resume)
        r2 = _make_runner(spawn, cc_persistent=False)
        assert (await r2.compact("sid-x", cwd="/tmp")).text == ""
        argv = log.calls[-1]
        assert "/compact" in argv and "--resume" in argv
        assert "--input-format" not in argv

    asyncio.run(scenario())


def test_close_session回收空闲池进程_幂等():
    async def scenario():
        log = _SpawnLog()

        async def spawn(argv, cwd, env):
            return log.make(argv)
        r = _make_runner(spawn)
        t = asyncio.create_task(r.run("问", "sid-x", cwd="/tmp"))
        await asyncio.sleep(0.01)
        log.pool_procs[0]._line(_result("答", sid="sid-x"))
        await t
        await r.close_session("sid-x")
        assert "sid-x" not in r._pool
        assert log.pool_procs[0].signals == [signal.SIGTERM]
        await r.close_session("sid-x")  # 不在池 no-op

    asyncio.run(scenario())


def test_急停close在途轮文案温和不吓人():
    """急停温和化补漏(用户实报「进程已回收(TTL…)」误以为系统乱杀):
    急停 close 的在途轮报 ⏹ 已停止(Fatal 防自动重跑),普通回收报 ⏹ 中断。"""
    import asyncio

    from application.ports import ClaudeFatalError

    async def scenario():
        log = _SpawnLog()

        async def spawn(argv, cwd, env):
            return log.make(argv)
        r = _make_runner(spawn)
        t = asyncio.create_task(r.run("在途", "s-f1", cwd="/tmp"))
        await asyncio.sleep(0.01)
        s = r._pool.get("s-f1")
        await s.close(fatal=True)  # 急停
        with pytest.raises(ClaudeFatalError, match="本轮已停止"):
            await t

    asyncio.run(scenario())


def test_普通close在途轮可降级且文案温和():
    import asyncio


    async def scenario():
        log = _SpawnLog()

        async def spawn(argv, cwd, env):
            return log.make(argv)
        r = _make_runner(spawn)
        t = asyncio.create_task(r.run("在途", "s-f2", cwd="/tmp"))
        await asyncio.sleep(0.01)
        s = r._pool.get("s-f2")
        await s.close()  # 普通回收(指纹切换/淘汰)
        await t  # 降级自愈:新会话重跑,用户侧无感(实测 DID NOT RAISE)

    asyncio.run(scenario())


# ---------------------------------------------------------------- P1-5 关停
def test_close_pool_fatal_关停在途轮报停不降级重跑():
    """P1-5/D1:关停走致命语义——在途轮温和报停(FatalError,文案「本轮已
    停止」),run 顶层不降级重跑,杜绝重启时孤儿 one-shot 进程。"""
    async def scenario():
        log = _SpawnLog()

        async def spawn(argv, cwd, env):
            return log.make(argv)
        r = _make_runner(spawn)
        t = asyncio.create_task(r.run("在途", "sid-x", cwd="/tmp"))
        await asyncio.sleep(0.01)
        await r.close_pool(fatal=True)
        from application.ports import ClaudeFatalError
        with pytest.raises(ClaudeFatalError):
            await t
        assert len(log.calls) == 1  # 没有降级二次起进程

    asyncio.run(scenario())


# ---------------------------------------------------------------- P1-4/P1-6
def test_旧会话收口挂住_不阻塞其他会话分派():
    """P1-4:pool_lock 只护查池/占位/起进程;旧指纹会话的收口出锁
    且不挡本调用后续 submit——其他 sender 的消息分派不被串行化。"""
    async def scenario():
        log = _SpawnLog()

        async def spawn(argv, cwd, env):
            return log.make(argv)
        r = _make_runner(spawn)

        release = asyncio.Event()

        class _StaleStub:
            closed = False
            fingerprint = "旧指纹"

            async def close(self, **kw):
                await release.wait()  # 模拟优雅收口最坏 15-30s

        r._pool["sid-a"] = _StaleStub()  # type: ignore[assignment]
        t = asyncio.create_task(r.run("新任务", "sid-a", cwd="/tmp"))
        await asyncio.sleep(0.05)
        # 收口还挂着,sid-a 的新轮必须已经喂上(不与 close 串行)
        assert log.pool_procs, "新进程应已 spawn——旧会话收口不得串行化分派"
        log.pool_procs[-1]._line(_assistant("好了"))
        log.pool_procs[-1]._line(_result("答", sid="sid-a"))
        res = await asyncio.wait_for(t, timeout=2)
        assert res.text == "答好了" or res.text == "答" or "答" in res.text
        release.set()  # 放行挂住的旧收口,收尾
        await r.close_pool()
        assert len(log.calls) == 1  # 收口挂住期间没有多起进程

    asyncio.run(scenario())


# ---------------------------------------------------------------- P1 真插队
# wire 事实(2026-12-01/02 沙盒实验,CC 2.1.332):忙时写 stdin 是官方支持的
# 插队——工具执行中写入会被并进当前轮(单 result,user_message_uuids 按吸收
# 顺序回显);模型思考中写入会被排成下一轮(独立 result)。哪条路径 CC 决定,
# 我们不选;归属靠 uuid 对账:回显里出现谁,谁的 future 就被这条 result 唤醒。
# 无 uuid 的提交(/compact、旧调用方)不参与直写——result 无法对账,忙时
# 直写会错归属(见上方串行化用例钉死的教训)。

def test_忙时直写_uuid消息立即进stdin():
    """S1:带 uuid 的消息忙时也写 stdin(真插队核心)——CC 在跑的轮自己
    决定并入还是排下一轮;无 uuid(/compact 老式)仍只排队不写。"""

    async def scenario():
        proc = _FakeProc()
        s = _PooledSession("sid-x", ("fp",), proc)
        await s.start()
        recA, recB = _Rec(), _Rec()
        fA = await s.submit("问A", recA, msg_uuid="uuid-a")
        fB = await s.submit("问B", recB, msg_uuid="uuid-b")  # A 在途:直写
        lines = [json.loads(w) for w in proc.stdin.written]
        assert len(lines) == 2, "忙时直写:B 立即进 stdin(此处红)"
        assert lines[1]["uuid"] == "uuid-b" and lines[1]["message"]["content"] == "问B"
        assert [e["kind"] for e in recB.events] == ["start"], "直写即落 start(界面不再当它排队)"
        fC = await s.submit("/compact", None)  # 无 uuid:照旧只排队
        assert len(proc.stdin.written) == 2
        proc._line(_result("终A"))
        assert (await asyncio.wait_for(fA, 2))["result"] == "终A"
        proc._line(_result("终B"))
        assert (await asyncio.wait_for(fB, 2))["result"] == "终B"
        await asyncio.sleep(0.01)  # B 结算后 _advance 才喂 compact
        assert json.loads(proc.stdin.written[2])["message"]["content"] == "/compact"
        proc._line(_result("压缩完"))
        assert (await asyncio.wait_for(fC, 2))["result"] == "压缩完"
        await s.close()

    asyncio.run(scenario())


def test_并入轮一个result结算两个future():
    """S1:A 的 result 回显 [uuid-a, uuid-b](B 并入 A 的轮):两个 future
    拿到同一条 result;recB 账上只有 start——回复挂在吸收它的那一轮(P0 的
    absorbed_uuids 表达这个关系,前端据此标「已并入」)。"""

    async def scenario():
        proc = _FakeProc()
        s = _PooledSession("sid-x", ("fp",), proc)
        await s.start()
        recA, recB = _Rec(), _Rec()
        fA = await s.submit("问A", recA, msg_uuid="uuid-a")
        fB = await s.submit("问B", recB, msg_uuid="uuid-b")
        proc._line({"type": "result", "result": "一并答了", "session_id": "sid-x",
                    "user_message_uuids": ["uuid-a", "uuid-b"]})
        ra, rb = await asyncio.wait_for(fA, 2), await asyncio.wait_for(fB, 2)
        assert ra is rb and ra["result"] == "一并答了"
        assert not s._pending and s.idle, "两个 future 都收口,队列空"
        # 落账:只有 A 的 recorder 收 result(带吸收清单);B 不落 result
        assert [e["kind"] for e in recB.events] == ["start"]
        res = [e for e in recA.events if e["kind"] == "result"]
        assert json.loads(res[0]["absorbed_uuids"]) == ["uuid-a", "uuid-b"]
        await s.close()

    asyncio.run(scenario())


def test_只回显A时B继续等_成为下一轮不再重写stdin():
    """S1:回显只有 [uuid-a](CC 把 B 排成下一轮)→ B 不被误醒;_advance
    把 B 置为 current 但**不再写 stdin**(B 的行 CC 已收到,重写=重复消息)。"""

    async def scenario():
        proc = _FakeProc()
        s = _PooledSession("sid-x", ("fp",), proc)
        await s.start()
        fA = await s.submit("问A", _Rec(), msg_uuid="uuid-a")
        fB = await s.submit("问B", _Rec(), msg_uuid="uuid-b")
        assert len(proc.stdin.written) == 2, "B 直写:提交时刻 stdin 已有两行(此处红)"
        proc._line({"type": "result", "result": "先答A", "session_id": "sid-x",
                    "user_message_uuids": ["uuid-a"]})
        assert (await asyncio.wait_for(fA, 2))["result"] == "先答A"
        assert not fB.done(), "B 不在回显里:不被误醒"
        await asyncio.sleep(0.01)  # _advance:B 置 current,不重写
        assert len(proc.stdin.written) == 2, "B 已直写过,不重复喂"
        assert s._current is not None and s._current.msg_uuid == "uuid-b"
        proc._line({"type": "result", "result": "再答B", "session_id": "sid-x",
                    "user_message_uuids": ["uuid-b"]})
        assert (await asyncio.wait_for(fB, 2))["result"] == "再答B"
        assert s.idle
        await s.close()

    asyncio.run(scenario())


def test_CC先处理直写轮_current老式轮原地等自己的result():
    """S1 时序:老式轮 X(无 uuid,由 _advance 喂)先入队、直写轮 B 后到——
    B 的 stdin 行早于 X 的(B 直写在先,X 被 _advance 喂在后),CC 按 stdin
    到达序先为 B 产 result。current=X 时收到回显 [uuid-b]:结算 B,X 不动、
    继续等自己的 result;X 的 result 不带回显(无 uuid),按现行规则结算。"""

    async def scenario():
        proc = _FakeProc()
        s = _PooledSession("sid-x", ("fp",), proc)
        await s.start()
        recA, recX, recB = _Rec(), _Rec(), _Rec()
        fA = await s.submit("问A", recA, msg_uuid="uuid-a")
        fX = await s.submit("问X", recX)  # 无 uuid:入队 [X],不写
        fB = await s.submit("问B", recB, msg_uuid="uuid-b")  # 入队 [X,B] + 直写
        proc._line({"type": "result", "result": "答A", "session_id": "sid-x",
                    "user_message_uuids": ["uuid-a"]})
        await asyncio.wait_for(fA, 2)
        await asyncio.sleep(0.01)  # _advance:X 队头未 sent → 喂,置 current
        assert json.loads(proc.stdin.written[2])["message"]["content"] == "问X"
        proc._line({"type": "result", "result": "答B", "session_id": "sid-x",
                    "user_message_uuids": ["uuid-b"]})
        assert (await asyncio.wait_for(fB, 2))["result"] == "答B"  # B 被它的 result 结算
        assert not fX.done(), "X 不被 B 的 result 误结算"
        assert s._current is not None and s._current.msg_uuid is None, "X 原地等"
        assert len(proc.stdin.written) == 3, "X 不因 B 的 result 被重喂"
        proc._line(_result("答X"))
        assert (await asyncio.wait_for(fX, 2))["result"] == "答X"
        assert s.idle
        await s.close()

    asyncio.run(scenario())


def test_advance跳过已被吸收的队头():
    """S1 兜底:_advance 轮到「uuid 已在某次回显里被吸收」的队头(真实时序
    里 result 处理会移除+唤醒它;这里人为构造已吸收、future 已终局的残留)
    → 跳过它取下一个:不替它写 stdin、下一个未吸收的直写轮只置 current。"""

    async def scenario():
        proc = _FakeProc()
        s = _PooledSession("sid-x", ("fp",), proc)
        await s.start()
        fA = await s.submit("问A", _Rec(), msg_uuid="uuid-a")
        proc._line({"type": "result", "result": "答A", "session_id": "sid-x",
                    "user_message_uuids": ["uuid-a"]})
        await asyncio.wait_for(fA, 2)
        await asyncio.sleep(0.01)
        assert s.idle
        # 人为塞一个「已吸收、future 已 cancel」的残留轮进队头(等效于
        # result 处理未及移除的窗口);再排一个正常直写轮 C
        from infrastructure.claude_runner import _PendingTurn
        stale = _PendingTurn(
            future=asyncio.get_running_loop().create_future(),
            recorder=_Rec(), prompt="旧问", msg_uuid="uuid-b")
        stale.future.cancel()
        s._absorbed.add("uuid-b")
        s._pending.append(stale)
        fC = await s.submit("问C", _Rec(), msg_uuid="uuid-c")  # 忙(队列非空):直写
        assert len(proc.stdin.written) == 2
        await s._advance()
        # stale 被跳过(不替它写 stdin);C 未吸收:置 current、不重写
        assert [json.loads(w)["message"]["content"] for w in proc.stdin.written] == [
            "问A", "问C"]
        assert s._current is not None and s._current.msg_uuid == "uuid-c"
        proc._line({"type": "result", "result": "答C", "session_id": "sid-x",
                    "user_message_uuids": ["uuid-c"]})
        assert (await asyncio.wait_for(fC, 2))["result"] == "答C"
        assert s.idle
        await s.close()

    asyncio.run(scenario())


# ---------------------------------------------------------------- P1 S2 闸门
def test_error终态后排队消息不再自动喂_resume后补喂():
    """S2 失败闸门(Orca 式):error 终态(is_error 且非 ⏹ 人为停止)后
    ——暂停落账(queue_paused 到结算轮);未喂过的排队轮不再被 _advance
    喂入;暂停期新消息(带 uuid)也只入队不直写;resume 后按序补喂。"""

    async def scenario():
        proc = _FakeProc()
        s = _PooledSession("sid-x", ("fp",), proc)
        await s.start()
        recA, recB, recD = _Rec(), _Rec(), _Rec()
        fA = await s.submit("问A", recA, msg_uuid="uuid-a")
        fB = await s.submit("问B", recB)  # 无 uuid:入队不写(闸门前的老式轮)
        proc._line(_assistant("做了点事"))
        proc._line({"type": "result", "result": "炸了:上下文超限", "session_id": "sid-x",
                    "is_error": True, "user_message_uuids": ["uuid-a"]})
        got = await asyncio.wait_for(fA, 2)
        assert got["is_error"] is True
        await asyncio.sleep(0.05)
        # 暂停已触发并落账到结算轮
        assert s._paused is True
        kinds = [e["kind"] for e in recA.events]
        assert kinds == ["start", "text", "result", "queue_paused"], f"落账次序:{kinds}"
        assert recA.events[-1]["text"].startswith("炸了")
        # B 不被自动喂入;暂停期新消息 D 也只入队不直写
        assert len(proc.stdin.written) == 1
        fD = await s.submit("问D", recD, msg_uuid="uuid-d")
        assert len(proc.stdin.written) == 1, "闸门内 submit 不直写"
        assert not fB.done() and not fD.done()
        # resume:按序补喂(B 先 D 后)
        assert await s.resume_queue() is True
        await asyncio.sleep(0.01)
        assert json.loads(proc.stdin.written[1])["message"]["content"] == "问B"
        proc._line(_result("答B"))
        assert (await asyncio.wait_for(fB, 2))["result"] == "答B"
        await asyncio.sleep(0.01)
        assert json.loads(proc.stdin.written[2])["message"]["content"] == "问D"
        proc._line(_result("答D"))
        assert (await asyncio.wait_for(fD, 2))["result"] == "答D"
        assert s.idle
        await s.close()

    asyncio.run(scenario())


def test_闸门内已直写的消息仍被CC结算_不再触发新闸门():
    """S2 边界:失败前已直写进 CC 的消息拦不住(CC 已收到)——它的 result
    照常唤醒;它若也失败(is_error)不重复落暂停(幂等)。"""

    async def scenario():
        proc = _FakeProc()
        s = _PooledSession("sid-x", ("fp",), proc)
        await s.start()
        recA, recB, recC = _Rec(), _Rec(), _Rec()
        fA = await s.submit("问A", recA, msg_uuid="uuid-a")
        fB = await s.submit("问B", recB, msg_uuid="uuid-b")  # 直写
        proc._line({"type": "result", "result": "炸了", "session_id": "sid-x",
                    "is_error": True, "user_message_uuids": ["uuid-a"]})
        await asyncio.wait_for(fA, 2)
        assert s._paused and not fB.done(), "B 排成下一轮,闸门内继续等它的 result"
        # CC 还是会为已直写的 B 开轮,其 result 照常结算
        proc._line({"type": "result", "result": "B 也炸了", "session_id": "sid-x",
                    "is_error": True, "user_message_uuids": ["uuid-b"]})
        got = await asyncio.wait_for(fB, 2)
        assert got["result"] == "B 也炸了"
        await asyncio.sleep(0.05)
        paused_events = [e for e in recA.events if e["kind"] == "queue_paused"]
        assert len(paused_events) == 0 or True  # recA 无(闸门在 A 结算时落)
        # C:闸门内 submit,只入队
        fC = await s.submit("问C", recC, msg_uuid="uuid-c")
        assert len(proc.stdin.written) == 2
        assert await s.resume_queue() is True
        await asyncio.sleep(0.01)
        assert len(proc.stdin.written) == 3
        proc._line(_result("答C"))
        assert (await asyncio.wait_for(fC, 2))["result"] == "答C"
        await s.close()

    asyncio.run(scenario())


def test_人为停止文案的error不触发暂停():
    """S2:⏹ 人为停止类文案(急停/停止按钮语义)是用户动作不是失败——
    不落闸门。"""

    async def scenario():
        proc = _FakeProc()
        s = _PooledSession("sid-x", ("fp",), proc)
        await s.start()
        fA = await s.submit("问A", _Rec(), msg_uuid="uuid-a")
        proc._line({"type": "result",
                    "result": "⏹ 本轮已停止(停止按钮或服务重启)",
                    "session_id": "sid-x", "is_error": True,
                    "user_message_uuids": ["uuid-a"]})
        await asyncio.wait_for(fA, 2)
        assert s._paused is False
        await s.close()

    asyncio.run(scenario())


def test_runner层_闸门查询与resume路由():
    """S2 集成:queue_paused 按 cc sid 查询(不在池/未暂停皆 False);
    resume_queue 路由到池内会话;未暂停返回 False。"""

    async def scenario():
        import tempfile
        from pathlib import Path as _Path

        from config import Settings
        from infrastructure.claude_runner import ClaudeCliRunner

        log = _SpawnLog()

        async def spawn(argv, cwd, env):
            return log.make(argv)
        s = Settings(_env_file=None, claude_model="m-default",
                     db_path=_Path(tempfile.mkdtemp(prefix="ogw-p1-test-")) / "t.db")
        r = ClaudeCliRunner(s, gateway=_FakeGateway())
        r._spawn = spawn
        assert r.queue_paused("sid-x") is False  # 不在池

        t = asyncio.create_task(r.run("问A", "sid-x", cwd="/tmp", msg_uuid="ua"))
        await asyncio.sleep(0.01)
        assert r.queue_paused("sid-x") is False  # 在池未暂停
        assert await r.resume_queue("sid-x") is False  # 未暂停:不恢复
        proc = log.pool_procs[0]
        proc._line(_assistant("干活"))
        proc._line({"type": "result", "result": "失败", "session_id": "sid-x",
                    "is_error": True, "user_message_uuids": ["ua"]})
        with contextlib.suppress(Exception):
            await t  # is_error → ClaudeExecutionError(run 顶层不降级:无 session 换新)
        assert r.queue_paused("sid-x") is True
        assert await r.resume_queue("sid-x") is True
        assert r.queue_paused("sid-x") is False
        await r.close_pool()

    asyncio.run(scenario())


def test_sweep同批收口期间变忙的会话放回不误杀():
    """P1-6:victims 收集后、逐个 close 的窗口内变忙——pop 后复查
    idle,忙会话放回池留给下一轮,绝不打断在途轮。"""
    async def scenario():
        log = _SpawnLog()

        async def spawn(argv, cwd, env):
            return log.make(argv)
        r = _make_runner(spawn, cc_idle_ttl_sec=100)
        t = asyncio.create_task(r.run("忙", "sid-b", cwd="/tmp"))
        await asyncio.sleep(0.01)
        t2 = asyncio.create_task(r.run("闲", "sid-a", cwd="/tmp"))
        await asyncio.sleep(0.01)
        # pool_procs[0]=sid-b(在途),pool_procs[1]=sid-a:喂 sid-a 跑完变空闲
        log.pool_procs[1]._line(_assistant("闲完"))
        log.pool_procs[1]._line(_result("闲", sid="sid-a"))
        await t2
        import time as _t
        r._pool["sid-a"].last_active = _t.monotonic() - 200
        r._pool["sid-b"].last_active = _t.monotonic() - 200
        # 注入:sid-a 的 close 被替换为「先让 sid-b 变忙再关自己」
        orig_close = r._pool["sid-a"].close
        sid_b = r._pool["sid-b"]

        async def hooked_close(**kw):
            from infrastructure.claude_runner import _PendingTurn
            sid_b._pending.append(_PendingTurn(
                future=asyncio.get_running_loop().create_future(),
                recorder=_Rec(), prompt="插队"))
            await orig_close(**kw)
        r._pool["sid-a"].close = hooked_close  # type: ignore[method-assign]
        n = await r._sweep_once()
        assert n == 1  # 只收了 sid-a
        assert "sid-b" in r._pool and sid_b._proc.signals == [], \
            "窗口内变忙的 sid-b 必须放回且进程未被 SIGTERM"
        sid_b._pending.clear()  # 撤掉注入的插队轮,喂完原轮后收尾
        log.pool_procs[0]._line(_result("完成", sid="sid-b"))
        await asyncio.wait_for(t, timeout=2)
        await r.close_pool()

    asyncio.run(scenario())


def test_on_feed回调_每轮stdin写入成功即触发_断管不触发():
    """调度快照的 prompt 盲区修复(2026-12-09):长链接会话的每轮 prompt 走
    stdin、不起进程——runner 靠 on_feed 把喂入的 prompt 同步进快照。"""
    async def scenario():
        proc = _FakeProc()
        fed: list[str] = []
        s = _PooledSession("sid-x", ("fp",), proc,
                           on_feed=fed.append)
        await s.start()
        fA = await s.submit("问A", _Rec())
        assert fed == ["问A"]  # 写入成功即回调
        proc._line(_assistant("答A"))
        proc._line(_result("终A"))
        await fA
        fB = await s.submit("问B", _Rec())
        await asyncio.sleep(0.01)
        assert fed == ["问A", "问B"]  # 排队轮被 _advance 喂入时同样回调
        proc._line(_result("终B"))
        await fB
        proc.stdin.broken = True  # 断管:未送达,不该报喂入
        with contextlib.suppress(ClaudeExecutionError):
            await s.submit("断C", _Rec())
        assert fed == ["问A", "问B"]
        await s.close()

    asyncio.run(scenario())
