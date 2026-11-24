"""Sharer 端口实现:长文走本机 oss-share CLI 生成签名链接。

CLI 执行与 env 注入统一走 OssAdmin.run_cli(单处维护):业务分享与
控制台测试同源配置,不各自拼 env——否则控制台轮换 AK 后测试照绿、
业务分享继续用旧配置,失效即静默降级截断。
失败/超时一律返回 None,由用例归为截断降级。
"""
from __future__ import annotations

import tempfile
from pathlib import Path

from infrastructure.oss_admin import OssAdmin


class OssShareSharer:
    async def share(self, text: str, *, forever: bool = False) -> str | None:
        admin = OssAdmin()
        if not admin.resolve_cli():
            return None
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".md", prefix="open-go-work_", delete=False, encoding="utf-8"
        ) as f:
            f.write(text)
            path = f.name
        try:
            args = ["pub", path, "--render"] + (["--forever"] if forever else [])
            out = await admin.run_cli(*args)
            return next(
                (ln.strip() for ln in out.splitlines()
                 if ln.strip().startswith("https://")),
                None,
            )
        except Exception:
            return None  # 失败归为截断降级,不打断回复
        finally:
            Path(path).unlink(missing_ok=True)
