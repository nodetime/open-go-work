"""网关生命周期:yaml 渲染 + 子进程托管 + 就绪轮询(全 mock,零真进程)。"""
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
    s = Settings(db_path=tmp_path / "db.sqlite")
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
