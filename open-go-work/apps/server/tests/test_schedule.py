"""定时任务:域(cron 校验/人话)+ 服务(CRUD 即时装载/执行/失败告警)。"""
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from application.ports import ClaudeResult
from application.schedule_service import ScheduleService
from domain.schedule import describe_cron, validate_cron
from infrastructure.schedule_store import SchedulerRunner, SqliteScheduleStore, engine_for


class _FakeClaude:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[str, ...]]] = []
        self.modes: list[str | None] = []  # 无人值守派发的权限模式

    async def run(self, prompt, session_id=None, *, packs=(), **kw) -> ClaudeResult:
        self.calls.append((prompt, tuple(packs)))
        self.modes.append(kw.get("permission_mode"))
        return ClaudeResult(text="早报已推送", session_id=None)


class _FakeAlerter:
    def __init__(self) -> None:
        self.msgs: list[str] = []

    async def alert(self, text: str) -> None:
        self.msgs.append(text)


class _BoomClaude(_FakeClaude):
    async def run(self, prompt, session_id=None, *, packs=(), **kw) -> ClaudeResult:
        raise RuntimeError("mcp 连不上")


class _FakeScripts:
    """受控脚本桩:只认 daily_report.py,成败可配。"""

    def __init__(self, ok: bool = True) -> None:
        self.ran: list[str] = []
        self.ok = ok

    def list(self) -> list[dict[str, str]]:
        return [{"name": "daily_report.py", "doc": "每日晨报"}]

    def resolve(self, name: str) -> Path:
        if name != "daily_report.py":
            raise ValueError(f"脚本不存在: {name}")
        return Path("/scripts") / name

    async def run(self, name: str) -> str:
        self.ran.append(name)
        if not self.ok:
            raise RuntimeError("脚本退出码 1")
        return "运维晨报已推送"


@pytest.fixture()
async def svc(tmp_path: Path):
    store = SqliteScheduleStore(engine_for(tmp_path / "schedule.db"))
    claude, alerter = _FakeClaude(), _FakeAlerter()
    s = ScheduleService(store, SchedulerRunner(), claude=claude, alerter=alerter)
    s.start()
    yield s, claude, alerter
    s.shutdown()


class TestCronDomain:
    def test_任务类型_只认指令或脚本(self):
        from domain.schedule import validate_job_kind
        assert validate_job_kind("prompt") == (True, "")
        assert validate_job_kind("script") == (True, "")
        ok, err = validate_job_kind("shell")
        assert not ok and "任务类型" in err

    def test_校验_五段数字与通配(self):
        assert validate_cron("30 8 * * *") == (True, "")
        ok, err = validate_cron("30 8 * *")
        assert not ok and "五段" in err

    def test_人话_常用形态(self):
        assert describe_cron("30 8 * * *") == "每天 08:30"
        assert describe_cron("0 * * * *") == "每小时第 0 分"
        assert describe_cron("0 9 * * 1") == "每周一 09:00"
        assert describe_cron("0 9 1 * *") == "每月 1 日 09:00"
        assert describe_cron("*/5 * * * *") == "每 5 分钟"
        assert describe_cron("1,15 * * * *") == "1,15 * * * *"  # 不认识的形态原样


class TestScheduleService:
    async def test_建任务即装_禁用即卸(self, svc):
        s, _, _ = svc
        j = s.create("早报", "30 8 * * *", "跑 morning-brief", ["zhipu-mcp"])
        assert j["cron_hint"] == "每天 08:30"
        assert j["next_run_at"] is not None  # 已装载,下次运行可见
        off = s.set_enabled(j["id"], False)
        assert off["enabled"] is False
        assert off["next_run_at"] is None  # 卸载后无下次

    async def test_重启装载_调度器先起再装任务(self, tmp_path):
        """回归:库中已有任务时,start() 先 install 后起调度器,
        pending job 无 next_run_time,服务直接起不来。"""
        store = SqliteScheduleStore(engine_for(tmp_path / "schedule.db"))
        store.create_job(name="早报", cron="30 8 * * *", prompt="p", packs=())
        s = ScheduleService(store, SchedulerRunner(), claude=_FakeClaude())
        s.start()
        assert s.list_jobs()[0]["next_run_at"] is not None
        s.shutdown()

    async def test_非法cron拒绝(self, svc):
        s, _, _ = svc
        with pytest.raises(ValueError, match="五段"):
            s.create("x", "abc", "p")

    async def test_到点执行_落历史与last_run(self, svc):
        s, claude, _ = svc
        j = s.create("早报", "30 8 * * *", "跑 morning-brief", ["zhipu-mcp"])
        await s._fire(j["id"])
        assert claude.calls == [("跑 morning-brief", ("zhipu-mcp",))]
        runs = s.runs(j["id"])
        assert runs[0].status == "ok" and "早报已推送" in runs[0].output
        assert s.get(j["id"])["last_run_at"] is not None

    async def test_无人值守任务_全放行派发(self, svc):
        """prompt 类定时任务无人应答权限提示,必须显式 bypassPermissions
        (009e5ac 同语义)。回归:11-12~14 三天早报全卡死——此派发道漏了
        热修,全局 defaultMode=auto 检查器缺席,搜索/落盘工具全拒。"""
        s, claude, _ = svc
        j = s.create("早报", "0 9 * * *", "跑 morning-brief")
        await s._fire(j["id"])
        assert claude.modes == ["bypassPermissions"]

    async def test_执行失败_告警推微信(self, svc):
        s, _, alerter = svc
        j = s.create("坏任务", "30 8 * * *", "p")
        s._claude = _BoomClaude()
        await s._fire(j["id"])
        runs = s.runs(j["id"])
        assert runs[0].status == "failed" and "mcp 连不上" in runs[0].error
        assert any("坏任务" in m for m in alerter.msgs)

    async def test_执行后刷新next_run且last_run为北京时间(self, svc):
        """回归(10-05 事故排查):
        - _fire 此前不刷 next_run_at,UI 的「下次」停在装任务时刻的过期值;
        - _now_local() 裸 naive 被 _iso 当 UTC 二次 +8,last_run 显示未来时间。
        """
        s, _, _ = svc
        j = s.create("早报", "0 9 * * *", "p")
        s._store.mark_next_run(j["id"], None)  # 弄脏,模拟过期展示值
        await s._fire(j["id"])
        v = s.get(j["id"])
        assert v["next_run_at"] is not None  # 触发后从调度器恢复真实下次
        bj = timezone(timedelta(hours=8))
        last = datetime.strptime(v["last_run_at"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=bj)
        now_bj = datetime.now(UTC).astimezone(bj)
        assert abs((last - now_bj).total_seconds()) < 300  # 双加 8h 会差 28800

    async def test_删除清历史_404语义(self, svc):
        s, _, _ = svc
        j = s.create("t", "30 8 * * *", "p")
        assert s.delete(j["id"]) is True
        assert s.get(j["id"]) is None
        assert s.delete(j["id"]) is False

    async def test_脚本任务_不走CC直跑脚本(self, svc):
        """脚本形态:零模型开销——claude 一次都不被调,产出直落历史。"""
        s, claude, _ = svc
        scripts = _FakeScripts()
        s._scripts = scripts
        j = s.create("运维晨报", "0 9 * * *", "daily_report.py", kind="script")
        assert j["kind"] == "script"
        await s._fire(j["id"])
        assert claude.calls == []  # CC 未被调度
        assert scripts.ran == ["daily_report.py"]
        runs = s.runs(j["id"])
        assert runs[0].status == "ok" and "运维晨报已推送" in runs[0].output

    async def test_脚本任务_失败同样告警(self, svc):
        s, _, alerter = svc
        s._scripts = _FakeScripts(ok=False)
        j = s.create("坏脚本", "0 9 * * *", "daily_report.py", kind="script")
        await s._fire(j["id"])
        runs = s.runs(j["id"])
        assert runs[0].status == "failed" and "脚本退出码 1" in runs[0].error
        assert any("坏脚本" in m for m in alerter.msgs)

    async def test_登记脚本任务_不存在的脚本当场拒绝(self, svc):
        s, _, _ = svc
        s._scripts = _FakeScripts()
        with pytest.raises(ValueError, match="脚本不存在"):
            s.create("x", "0 9 * * *", "nosuch.py", kind="script")

    async def test_非法任务类型拒绝(self, svc):
        s, _, _ = svc
        with pytest.raises(ValueError, match="任务类型"):
            s.create("x", "0 9 * * *", "p", kind="shell")

    async def test_编辑任务_指令改完即时生效(self, svc):
        """prompt 二次编辑:改的是库(真源),到点/手动触发都跑新指令。"""
        s, claude, _ = svc
        j = s.create("早报", "30 8 * * *", "旧指令", ["旧包"])
        u = s.update(j["id"], "早报v2", "30 8 * * *", "新指令", ["zhipu-mcp"])
        assert u is not None
        assert u["name"] == "早报v2" and u["prompt"] == "新指令"
        assert u["packs"] == ["zhipu-mcp"]
        await s._fire(j["id"])
        assert claude.calls == [("新指令", ("zhipu-mcp",))]

    async def test_编辑任务_改cron重装下次运行(self, svc):
        s, _, _ = svc
        j = s.create("早报", "30 8 * * *", "p")
        u = s.update(j["id"], "早报", "0 9 * * 1", "p")
        assert u is not None
        assert u["cron_hint"] == "每周一 09:00"
        assert u["next_run_at"] is not None  # 重装后下次运行可见

    async def test_编辑任务_非法cron拒绝_原值不动(self, svc):
        s, _, _ = svc
        j = s.create("早报", "30 8 * * *", "旧指令")
        with pytest.raises(ValueError, match="五段"):
            s.update(j["id"], "早报", "abc", "新指令")
        assert s.get(j["id"])["prompt"] == "旧指令"  # 拒绝即无副作用

    async def test_编辑任务_改脚本名须受控(self, svc):
        s, _, _ = svc
        s._scripts = _FakeScripts()
        j = s.create("晨报", "0 9 * * *", "daily_report.py", kind="script")
        with pytest.raises(ValueError, match="脚本不存在"):
            s.update(j["id"], "晨报", "0 9 * * *", "nosuch.py", kind="script")

    async def test_编辑不存在任务_None语义(self, svc):
        s, _, _ = svc
        assert s.update(999, "x", "0 9 * * *", "p") is None
