"""网关生命周期:yaml 渲染 + 子进程托管 + 就绪轮询(全 mock,零真进程)。"""
import logging
import sys
from types import ModuleType

from config import Settings
from domain.model_router import ModelEntry
from infrastructure.model_gateway import LitellmGateway


class FakeModelStore:
    def __init__(self, *entries):
        self.entries = list(entries)

    def list_all(self):
        return self.entries


class FakeProc:
    """子进程哨兵:is_running 的 _proc 非空检查 + stop() 的 terminate/wait。"""

    def terminate(self) -> None:
        pass

    async def wait(self) -> int:
        return 0


class DeadProc(FakeProc):
    """spawn 成功但进程秒退(端口被占/yaml 无效)后的僵尸句柄。"""

    def terminate(self) -> None:
        raise ProcessLookupError


def gw(tmp_path, entries) -> LitellmGateway:
    # _env_file=None:与生产 .env(可能已配 external 三项)完全隔离
    s = Settings(_env_file=None, db_path=tmp_path / "db.sqlite")
    return LitellmGateway(s, FakeModelStore(*entries))


def test_yaml渲染含启用条目与master_key(tmp_path):
    g = gw(tmp_path, [ModelEntry(alias="glm", litellm_model="openai/glm-4.7",
                                 api_key="sk-1", base_url="https://api.z.ai/api/public")])
    text = g._render_yaml()
    assert "model_name: glm" in text and "openai/glm-4.7" in text
    assert "api_key: sk-1" in text and "api_base: https://api.z.ai/api/public" in text
    assert g._master_key  # 生成过 master key
    # CLI 无 --master_key 选项,鉴权 key 只能落 general_settings(文件 0600,
    # 同文件本就含 provider api_key)
    assert f"master_key: {g._master_key}" in text


def test_yaml含drop_params与停用排除(tmp_path):
    g = gw(tmp_path, [ModelEntry(alias="on", litellm_model="x"),
                      ModelEntry(alias="off", litellm_model="y", enabled=False)])
    text = g._render_yaml()
    # PyYAML(YAML 1.1) 对 "on" 加引号防布尔歧义,读回仍是字符串
    assert "model_name: 'on'" in text and "model_name: off" not in text
    assert "drop_params: true" in text


async def test_无启用条目_start直接off(tmp_path):
    g = gw(tmp_path, [])
    await g.start()
    assert g.state() == "off" and g.is_running() is False


async def test_litellm未安装_start直落off(tmp_path, monkeypatch, caplog):
    g = gw(tmp_path, [ModelEntry(alias="on", litellm_model="x")])
    monkeypatch.setitem(sys.modules, "litellm", None)  # None → import 抛 ImportError
    with caplog.at_level("ERROR"):
        await g.start()
    assert g.state() == "off" and g.is_running() is False


async def test_start就绪后running_stop后off(tmp_path, monkeypatch):
    g = gw(tmp_path, [ModelEntry(alias="on", litellm_model="x")])
    monkeypatch.setitem(sys.modules, "litellm", ModuleType("litellm"))  # 探测放行
    procs: list[object] = []

    async def fake_spawn(gw_self, args):
        procs.append(args)
        gw_self._proc = FakeProc()  # is_running/stop 依赖 _proc 非空
        return True

    async def fake_healthy(gw_self, url):
        return True

    monkeypatch.setattr(LitellmGateway, "_spawn", fake_spawn)
    monkeypatch.setattr(LitellmGateway, "_wait_healthy", fake_healthy)
    await g.start()
    assert g.state() == "running" and g.is_running() is True
    # 入口是 venv 的 litellm console script(包无 __main__,python -m 直接秒退);
    # 该版本 CLI 无 --master_key 选项,鉴权 key 走 yaml 的 general_settings
    assert procs and procs[0][0].endswith("/litellm") and "--config" in procs[0]
    assert "--master_key" not in procs[0]
    await g.stop()
    assert g.is_running() is False


async def test_stop时进程已死_terminate异常不炸穿(tmp_path):
    g = gw(tmp_path, [ModelEntry(alias="on", litellm_model="x")])
    g._proc = DeadProc()
    g._state = "running"
    await g.stop()  # 秒退进程 terminate 抛 ProcessLookupError,不得炸穿调用方
    assert g._proc is None and g.state() == "off" and g.is_running() is False


# --------------------------------------------------------- external 模式(ADR-014)
def ext_gw(tmp_path, *, url="https://litellm.example/", key="sk-ext",
           entries=()) -> LitellmGateway:
    s = Settings(db_path=tmp_path / "db.sqlite", gateway_mode="external",
                 gateway_url=url, gateway_key=key)
    return LitellmGateway(s, FakeModelStore(*entries))


def test_external模式_base_url去尾斜杠_api_key直返(tmp_path):
    g = ext_gw(tmp_path)
    assert g.base_url() == "https://litellm.example"  # 尾斜杠剥掉
    assert g.api_key() == "sk-ext"


def test_port按模式解析_external_URL口_local监听口(tmp_path):
    """GatewayStatus.port 数据源:external=URL 解析口(scheme 兜底),
    local=本地 gateway_port(现状不变);external URL 空=回落本地口。"""
    assert ext_gw(tmp_path, url="http://127.0.0.1:4000").port() == 4000
    assert ext_gw(tmp_path, url="https://gw.example").port() == 443  # https 缺省
    assert ext_gw(tmp_path, url="http://gw.example").port() == 80  # http 缺省
    assert ext_gw(tmp_path, url="  ").port() == 4600  # URL 空:回落 local 口
    assert gw(tmp_path, []).port() == 4600  # local 模式原样


def test_external模式_is_running只看state(tmp_path):
    g = ext_gw(tmp_path)
    assert g.is_running() is False  # 无子进程可依,off 即不 running
    g._state = "running"
    assert g.is_running() is True and g._proc is None


async def test_external模式_start成功_probe通过_不spawn不落yaml(tmp_path, monkeypatch):
    g = ext_gw(tmp_path, entries=[ModelEntry(alias="on", litellm_model="x")])
    probed: list[str] = []
    reconciled: list[str] = []

    async def fake_probe(gw_self) -> bool:
        probed.append("ok")
        return True

    async def fake_reconcile(gw_self):
        from infrastructure.gateway_sync import SyncReport

        reconciled.append("ok")
        return SyncReport(synced=["on"])

    async def fail_spawn(gw_self, args):
        raise AssertionError("external 模式不得 spawn 本地子进程")

    def fail_render(gw_self):
        raise AssertionError("external 模式不得渲染/落盘 yaml")

    monkeypatch.setattr(LitellmGateway, "_probe_external", fake_probe)
    monkeypatch.setattr(LitellmGateway, "reconcile_models", fake_reconcile)
    monkeypatch.setattr(LitellmGateway, "_spawn", fail_spawn)
    monkeypatch.setattr(LitellmGateway, "_render_yaml", fail_render)
    await g.start()
    assert g.state() == "running" and g.is_running() is True
    assert probed == ["ok"]
    assert reconciled == ["ok"]  # 2026-12-06 表驱动:probe 通过即对账一次(D3 c)
    assert not (tmp_path / "litellm.yaml").exists()
    await g.stop()  # external 收口:running → off,无子进程可杀
    assert g.state() == "off"


async def test_external对账失败不影响网关状态(tmp_path, monkeypatch, caplog):
    """D1 b:表已落账,同步失败只 WARNING,网关照常 running(黄点自愈)。"""
    from infrastructure.gateway_sync import GatewaySync, SyncReport

    g = ext_gw(tmp_path, entries=[ModelEntry(alias="on", litellm_model="x")])

    async def fake_probe(gw_self) -> bool:
        return True

    async def failing_reconcile(sync_self, entries):
        return SyncReport(failed=["on"])

    monkeypatch.setattr(LitellmGateway, "_probe_external", fake_probe)
    # patch 同步器内层:让 reconcile_models 本体真跑(打 WARNING、存 last_sync)
    monkeypatch.setattr(GatewaySync, "reconcile", failing_reconcile)
    _revive_module_logger(caplog)
    with caplog.at_level("WARNING"):
        await g.start()
    assert g.state() == "running"  # 同步失败不打 failed
    assert any("自愈" in rec.getMessage() for rec in caplog.records)
    assert g.last_sync is not None and g.last_sync.failed == ["on"]


def _revive_module_logger(caplog) -> None:
    """让模块 logger 的 ERROR 可被 caplog 断言(全量跑时的两处污染自愈):
    1) migrations/env.py 的 fileConfig 默认 disable_existing_loggers=True,
       收集期已创建的 infrastructure.model_gateway logger 会被置 disabled;
    2) import main 的测试触发 setup_logging 清根,caplog 装在 root 的
       捕获 handler 被移除。两处都在此复位。"""
    logging.getLogger("infrastructure.model_gateway").disabled = False
    logging.getLogger().addHandler(caplog.handler)


async def test_external模式_probe失败_failed带ERROR(tmp_path, monkeypatch, caplog):
    g = ext_gw(tmp_path)

    async def fake_probe(gw_self) -> bool:
        return False

    monkeypatch.setattr(LitellmGateway, "_probe_external", fake_probe)
    _revive_module_logger(caplog)
    with caplog.at_level("ERROR"):
        await g.start()
    assert g.state() == "failed" and g.is_running() is False
    assert any("探测失败" in rec.getMessage() for rec in caplog.records)


async def test_external模式_url为空_启动即failed带ERROR(tmp_path, caplog):
    g = ext_gw(tmp_path, url="  ")
    _revive_module_logger(caplog)
    with caplog.at_level("ERROR"):
        await g.start()
    assert g.state() == "failed" and g.is_running() is False
    assert any("GATEWAY_URL" in rec.getMessage() for rec in caplog.records)


async def test_probe外部端点_3次指数退避_URL拼接(tmp_path, monkeypatch):
    """探测行为:GET {url}/health/liveliness;败后 1s/2s 退避共 3 次。"""
    import httpx

    import infrastructure.model_gateway as mg

    class _Client:
        """AsyncClient 替身:handler(url) → Response 或抛 httpx 错。"""

        def __init__(self, handler) -> None:
            self._h = handler

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, timeout=None):
            return self._h(url)

    g = ext_gw(tmp_path)
    urls: list[str] = []

    def ok(url):
        urls.append(url)
        return httpx.Response(200)

    monkeypatch.setattr(mg.httpx, "AsyncClient", lambda: _Client(ok))
    sleeps: list[float] = []

    async def fake_sleep(sec):
        sleeps.append(sec)

    monkeypatch.setattr(mg.asyncio, "sleep", fake_sleep)
    assert await g._probe_external() is True
    assert urls == ["https://litellm.example/health/liveliness"]
    assert sleeps == []  # 首次尝试即成功,零退避

    urls.clear()

    def refuse(url):
        urls.append(url)
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(mg.httpx, "AsyncClient", lambda: _Client(refuse))
    assert await g._probe_external() is False
    assert len(urls) == 3  # 恰好 3 次尝试
    assert sleeps == [1.0, 2.0]  # 指数退避,总等待 3s(<10s)


async def test_local默认_无env零变化_start按本地路径走off(tmp_path):
    """回滚开关:不配 gateway_mode(默认 local)时 external 分支完全不介入。"""
    g = gw(tmp_path, [])  # Settings 无 gateway_mode → local
    assert g._is_external() is False
    await g.start()
    assert g.state() == "off"  # 无启用条目:与旧版一致的本地语义
