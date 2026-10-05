"""Sharer 端口实现:长文走本机 oss-share CLI 生成签名链接。"""
from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path


def _resolve_cli() -> str | None:
    """CLI 绝对路径:服务进程 PATH 短(systemd 注入),~/.local/bin 需显式解析。"""
    for c in (
        Path.home() / ".local" / "bin" / "oss-share",
        Path("/usr/local/bin") / "oss-share",
        Path("/usr/bin") / "oss-share",
    ):
        if c.is_file():
            return str(c)
    return None


def _site_env() -> dict[str, str]:
    """oss2 依赖在用户站点目录(系统 python 默认不认),显式注入 PYTHONPATH。"""
    site = Path.home() / ".local" / "lib" / "python3.12" / "site-packages"
    return {"PYTHONPATH": str(site)} if site.is_dir() else {}


class OssShareSharer:
    async def share(self, text: str) -> str | None:
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".md", prefix="wxrot_", delete=False, encoding="utf-8"
        ) as f:
            f.write(text)
            path = f.name
        try:
            try:
                import os
                cli = _resolve_cli()
                if not cli:
                    return None
                env_add = _site_env()
                proc = await asyncio.create_subprocess_exec(
                    cli,
                    "pub",
                    path,
                    "--render",
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT,
                    env={**os.environ, **env_add} if env_add else None,
                )
            except FileNotFoundError:
                return None
            out, _ = await asyncio.wait_for(proc.communicate(), timeout=60)
            for line in out.decode(errors="replace").splitlines():
                if line.strip().startswith("https://"):
                    return line.strip()
            return None
        except TimeoutError:
            return None
        finally:
            Path(path).unlink(missing_ok=True)
