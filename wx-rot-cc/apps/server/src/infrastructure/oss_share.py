"""Sharer 端口实现:长文走本机 oss-share CLI 生成签名链接。"""
from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path


class OssShareSharer:
    async def share(self, text: str) -> str | None:
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".md", prefix="wxrot_", delete=False, encoding="utf-8"
        ) as f:
            f.write(text)
            path = f.name
        try:
            try:
                proc = await asyncio.create_subprocess_exec(
                    "oss-share",
                    "pub",
                    path,
                    "--render",
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT,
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
