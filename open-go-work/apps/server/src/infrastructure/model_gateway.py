"""LiteLLM 网关:CC 经它访问任意 provider,两种形态(ADR-014 D1)。

local(默认):server 托管子进程,CC 经 127.0.0.1 端口访问。设计稿 §6:
无启用条目不启动(升级零变化);CRUD 后 restart;随 server 生命周期退出;
master key 随 yaml 落盘(0600,同文件本就含 provider key)。
external:外部 LiteLLM 端点(OGW_GATEWAY_URL/KEY)——不 spawn 子进程、
不写 yaml,启动做 /health/liveliness probe(3 次指数退避)+ 一次模型
对账(2026-12-06 表驱动:probe 通过后把 model_config 表投影进网关 DB,
GatewaySync;CRUD 路由的 restart() 即「同步」——别名路由不再靠手工配置
外部侧,config.yaml 降级为种子兜底层);local 即回滚开关,两路径互不侵扰。
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import secrets
import sys
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urlparse

import httpx
import yaml

from infrastructure.gateway_sync import GatewaySync, SyncReport

if TYPE_CHECKING:
    from application.ports import ModelStore
    from config import Settings

logger = logging.getLogger(__name__)


class LitellmGateway:
    def __init__(self, settings: Settings, models: ModelStore) -> None:
        self._s = settings
        self._models = models
        self._proc: asyncio.subprocess.Process | None = None
        self._state = "off"  # off | starting | running | failed
        # 12-05 审计修复:start/stop/restart 并发可达且无锁,双 spawn
        # 交错可留孤儿 litellm 占死端口——操作串行化
        self._op_lock = asyncio.Lock()
        self._master_key = ""
        # 2026-12-06 表驱动:external 形态的表→网关 DB 同步器(与最近一次
        # 对账结果;local 形态不用,sync_status 恒 None)
        self._sync = GatewaySync(
            self._s.gateway_url.rstrip("/"), self._s.gateway_key)
        self.last_sync: SyncReport | None = None

    def _is_external(self) -> bool:
        return self._s.gateway_mode == "external"

    def state(self) -> str:
        return self._state

    def is_running(self) -> bool:
        if self._is_external():  # 无子进程可依,状态即真相
            return self._state == "running"
        return self._state == "running" and self._proc is not None

    def base_url(self) -> str:
        if self._is_external():
            return self._s.gateway_url.rstrip("/")
        return f"http://127.0.0.1:{self._s.gateway_port}"

    def api_key(self) -> str:
        if self._is_external():
            return self._s.gateway_key
        return self._master_key

    def port(self) -> int:
        """对外呈现的网关端口:local=本地监听口;external=URL 解析口
        (缺省按 scheme 兜底 443/80)——GatewayStatus.port 的唯一数据源。"""
        if self._is_external() and self._s.gateway_url.strip():
            u = urlparse(self._s.gateway_url.rstrip("/"))
            return u.port or (443 if u.scheme == "https" else 80)
        return self._s.gateway_port

    def enabled_entries(self) -> list:
        return [e for e in self._models.list_all() if e.enabled]

    def _render_yaml(self) -> str:
        if not self._master_key:
            self._master_key = secrets.token_hex(16)
        model_list = []
        for e in self.enabled_entries():
            params: dict[str, str] = {"model": e.litellm_model}
            if e.api_key:
                params["api_key"] = e.api_key
            if e.base_url:
                params["api_base"] = e.base_url
            model_list.append({"model_name": e.alias, "litellm_params": params})
        return yaml.safe_dump(
            {"model_list": model_list,
             "litellm_settings": {"drop_params": True},
             "general_settings": {"master_key": self._master_key}},
            allow_unicode=True,
        )

    async def start(self) -> None:
        async with self._op_lock:  # 12-05 审计修复:操作串行化防双 spawn
            await self._start()

    async def _start(self) -> None:
        if self._is_external():  # ADR-014:外部端点只 probe,不托管子进程
            await self._start_external()
            return
        if not self.enabled_entries():
            self._state = "off"
            return
        try:
            import litellm  # noqa: F401  可选依赖探测
        except ImportError:
            logger.error("litellm 未安装:uv pip install -e '.[gateway]' 后重启网关")
            self._state = "off"
            return
        self._state = "starting"
        path = Path(self._s.db_path).parent / "litellm.yaml"
        path.write_text(self._render_yaml(), encoding="utf-8")
        path.chmod(0o600)
        # 入口用 venv 的 litellm console script:包本身无 __main__,
        # python -m litellm 会秒退;该版本 CLI 也无 --master_key 选项,
        # 鉴权 key 由 _render_yaml 落 general_settings(文件 0600,同含 provider key)
        cli = Path(sys.executable).with_name("litellm")
        args = [str(cli), "--config", str(path),
                "--host", "127.0.0.1", "--port", str(self._s.gateway_port)]
        if not await self._spawn(args):
            self._state = "failed"
            return
        if not await self._wait_healthy(f"{self.base_url()}/health/liveliness"):
            await self.stop()
            self._state = "failed"
            logger.error("网关 30s 内未就绪,标记 failed;CC 将降级直连")
            return
        self._state = "running"
        logger.info("LiteLLM 网关就绪 %s(%d 个模型)", self.base_url(),
                    len(self.enabled_entries()))

    async def _start_external(self) -> None:
        """external 形态启动:URL 缺配即 failed;probe 通过才 running。

        无子进程、无 yaml、无本地模型配置——别名映射在外部 LiteLLM 侧,
        model_config 目录仅作前端可选集。probe 失败标记 failed 并 ERROR,
        CC 链路将由 runner 抛 GatewayUnavailableError 快速失败(UI 红灯)。
        """
        if not self._s.gateway_url.strip():
            self._state = "failed"
            logger.error(
                "gateway_mode=external 但 OGW_GATEWAY_URL 为空:网关标记 failed,"
                "请在 .env 配置外部 LiteLLM 地址或改回 OGW_GATEWAY_MODE=local")
            return
        self._state = "starting"
        if await self._probe_external():
            self._state = "running"
            logger.info("外部 LiteLLM 网关就绪 %s", self.base_url())
            # 2026-12-06 表驱动(决策 D3 c):启动即对账一次——服务重启/网关
            # 重建后的漂移自愈;同步失败不影响网关状态(表已落账,黄点自愈)
            await self.reconcile_models()
        else:
            self._state = "failed"
            logger.error(
                "外部 LiteLLM 网关探测失败(3 次指数退避):%s;网关标记 failed,"
                "CC 会话将不可用直至恢复", self.base_url())

    async def reconcile_models(self) -> SyncReport:
        """把 model_config 表的 enabled 条目全量投影进网关 DB(external 专用)。

        local 形态的同步通道是 _render_yaml 渲染子进程,不走这里。
        """
        if not self._is_external():
            return SyncReport()
        self.last_sync = await self._sync.reconcile(self.enabled_entries())
        r = self.last_sync
        if r.ok():
            logger.info(
                "网关对账完成:写入 %d 条,下架 %d 条(%s)",
                len(r.synced), len(r.removed),
                ",".join(r.synced) or "-")
        else:
            logger.warning(
                "网关对账有失败(D1 b 落账自愈):失败 %s", ",".join(r.failed))
        return r

    async def sync_status(self) -> dict[str, bool] | None:
        """各别名是否已在网关名单(公开视角 GET /v1/models,种子+DB 合并)。

        网关不可达/local 形态返回 None——界面灰点「未知」,不猜。
        """
        if not self._is_external():
            return None
        names = await self._sync.gateway_model_names()
        if names is None:
            return None
        return {e.alias: e.alias in names for e in self._models.list_all()}

    async def _probe_external(self) -> bool:
        """外部端点健康探测:GET /health/liveliness,3 次指数退避共 <10s。

        与 local 的 _wait_healthy(30s 轮询等子进程就绪)语义不同:外部
        服务要么通要么尽快报 failed,启动序列不等慢网关。
        """
        url = self._s.gateway_url.rstrip("/") + "/health/liveliness"
        delays = (0.0, 1.0, 2.0)  # 首次立即,败后 1s/2s 退避
        for delay in delays:
            if delay:
                await asyncio.sleep(delay)
            try:
                async with httpx.AsyncClient() as c:
                    r = await c.get(url, timeout=1.5)
                if r.status_code < 500:
                    return True
            except httpx.HTTPError:
                continue
        return False

    async def restart(self) -> None:
        # 12-05 审计修复:start/stop/restart 并发可达(多路由触发)且无锁,
        # 双 spawn 交错可留孤儿 litellm 占死端口——操作串行化
        async with self._op_lock:
            await self._stop()
            await self._start()

    async def stop(self) -> None:
        async with self._op_lock:  # 12-05 审计修复:操作串行化
            await self._stop()

    async def _stop(self) -> None:
        if self._proc is not None:
            # 子进程可能已秒退(端口被占/yaml 无效,watcher 收割后句柄僵尸化):
            # terminate 会抛 ProcessLookupError——容错吞掉,失守也必须降级不炸穿
            with contextlib.suppress(ProcessLookupError, OSError):
                self._proc.terminate()
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(self._proc.wait(), timeout=5)
            self._proc = None
        if self._state in ("running", "starting"):
            self._state = "off"

    async def _spawn(self, args: list[str]) -> bool:
        # litellm 记账路径需 PG + prisma client;env 继承补两条:
        # DATABASE_URL(记账库)与 venv bin 进 PATH(prisma generate 要找 console 脚本)
        env = {**os.environ}
        if self._s.gateway_db_url:
            env["DATABASE_URL"] = self._s.gateway_db_url
        venv_bin = Path(sys.executable).parent
        env["PATH"] = f"{venv_bin}:{env.get('PATH', '')}"
        try:
            self._proc = await asyncio.create_subprocess_exec(
                *args, stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL, env=env)
            return True
        except (OSError, FileNotFoundError) as e:
            logger.error("网关子进程启动失败: %s", e)
            return False

    async def _wait_healthy(self, url: str, timeout: float = 30.0) -> bool:
        deadline = asyncio.get_event_loop().time() + timeout
        while asyncio.get_event_loop().time() < deadline:
            try:
                async with httpx.AsyncClient() as c:
                    r = await c.get(url, timeout=1.0)
                if r.status_code < 500:
                    return True
            except httpx.HTTPError:
                pass
            await asyncio.sleep(0.5)
        return False
