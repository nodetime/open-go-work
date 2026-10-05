"""Sharer 端口实现:长文走本机 oss-share CLI 生成签名链接。

CLI 解析与用户站点环境与 oss_admin 同源(单处维护);
失败/超时一律返回 None,由用例归为截断降级。
"""
from __future__ import annotations

import asyncio
import os
import tempfile
from pathlib import Path

from infrastructure.oss_admin import USER_SITE, OssAdmin


class OssShareSharer:
    async def share(self, text: str) -> str | None:
        cli = OssAdmin().resolve_cli()
        if not cli:
            return None
        env = {**os.environ, "PYTHONPATH": str(USER_SITE)} if USER_SITE.is_dir() else None
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".md", prefix="wxrot_", delete=False, encoding="utf-8"
        ) as f:
            f.write(text)
            path = f.name
        try:
            proc = await asyncio.create_subprocess_exec(
                cli, "pub", path, "--render",
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
                env=env,
            )
            out, _ = await asyncio.wait_for(proc.communicate(), timeout=60)
            return next(
                (ln.strip() for ln in out.decode(errors="replace").splitlines()
                 if ln.strip().startswith("https://")),
                None,
            )
        except TimeoutError:
            return None
        finally:
            Path(path).unlink(missing_ok=True)
