"""LiteLLM 网关:server 托管子进程,CC 经 127.0.0.1 端口访问任意 provider。

设计稿 §6:无启用条目不启动(升级零变化);CRUD 后 restart;
随 server 生命周期退出;master key 随 yaml 落盘(0600,同文件本就含 provider key)。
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

import httpx
import yaml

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
        self._master_key = ""

    def state(self) -> str:
        return self._state

    def is_running(self) -> bool:
        return self._state == "running" and self._proc is not None

    def base_url(self) -> str:
        return f"http://127.0.0.1:{self._s.gateway_port}"

    def api_key(self) -> str:
        return self._master_key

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

    async def restart(self) -> None:
        await self.stop()
        await self.start()

    async def stop(self) -> None:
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
