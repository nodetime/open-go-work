"""OSS 能力管理:设置页的检测/配置/测通路闭环(SaaS 化基建)。

oss-share 是平台内置能力(2026-12-07 纳入本体):脚本在仓库 packs/platform
(单包多技能,同日合并——见 claude_runner.PLATFORM_PACKS),
依赖 oss2/markdown 是服务的项目依赖(uv sync 即齐),不再借用户级 skill、
~/.local/bin 链接与 pip --user。全平台调 oss-share 只走 run_cli 一个入口
(业务分享 / 测通路 / 凭证测活 / 技能备份),同一脚本、同一解释器、同一配置源。

配置真源:~/.config/oss-share/env(AK/SK/bucket/endpoint 四变量,600 权限)。
run_cli 显式传 OSS_SHARE_ENV 指向它——优先级确定,不被 skill 目录内嵌 .env 掩盖。
"""
from __future__ import annotations

import asyncio
import contextlib
import importlib.metadata
import os
import re
import sys
from pathlib import Path

from domain.timeutil import now_utc, to_display

# 仓库内脚本(代码相对定位:不随 OGW_PACK_ROOT 漂移,平台代码与内置包同版本发布)
# 内置插件根:与 claude_runner.BUILTIN_PACK_ROOT 同一相对定位,但取
# platform 包下(不 import runner——两模块零耦合,路径漂移由
# test_builtin_packs 的结构断言锁住)
OSS_SHARE_SCRIPT = (Path(__file__).resolve().parents[2] / "packs" / "platform"
                    / "skills" / "oss-share" / "scripts" / "oss-share.py")
_CLI_TIMEOUT_SEC = 60.0

_KEYS = ("OSS_ACCESS_KEY_ID", "OSS_SECRET_ACCESS_KEY", "OSS_BUCKET", "OSS_ENDPOINT")

# 配置值白名单:防换行伪造额外 env 行 / 引号空格与 dotenv 解析漂移
_VALUE_RE = re.compile(r"^[A-Za-z0-9_.:+/-]{1,512}$")


def managed_env_path() -> Path:
    """托管配置文件位置(调用时取 HOME:测试与多用户部署都按当前用户解析)。"""
    return Path.home() / ".config" / "oss-share" / "env"


class OssAdmin:
    def __init__(self, managed_env: Path | None = None, script: Path | None = None) -> None:
        self._managed = managed_env or managed_env_path()
        self._script = script or OSS_SHARE_SCRIPT
        self.last_test: dict | None = None
        self.last_install: dict | None = None
        self.installing = False  # 接口形状保留:依赖随 uv sync 安装后不再有后台安装
        self._deps: dict | None = None  # 探测缓存(路径/版本不变进程生命周期)

    # ---- 检测 ----
    def status(self) -> dict:
        cfg = self._read_effective()
        return {
            "deps": self._probe_deps(),
            "config": {
                "configured": self.configured(),
                "key_id": _mask(cfg.get("OSS_ACCESS_KEY_ID", "")),
                "bucket": cfg.get("OSS_BUCKET", ""),
                "endpoint": cfg.get("OSS_ENDPOINT", ""),
                "managed": self._managed.exists(),
            },
            "last_test": self.last_test,
            "installing": self.installing,
            "last_install": self.last_install,
        }

    def configured(self) -> bool:
        cfg = self._read_effective()
        return all(cfg.get(k) for k in _KEYS)

    # ---- 配置 ----
    def save(self, access_key_id: str, secret: str, bucket: str, endpoint: str) -> None:
        if not all((access_key_id, secret, bucket, endpoint)):
            raise ValueError("四项配置(access key/secret/bucket/endpoint)都必填")
        for label, v in (("access key", access_key_id), ("secret", secret),
                         ("bucket", bucket), ("endpoint", endpoint)):
            if not _VALUE_RE.match(v):
                raise ValueError(f"{label} 含非法字符(允许:字母数字与 . : + / -)")
        self._managed.parent.mkdir(parents=True, exist_ok=True)
        body = "\n".join([
            f"OSS_ACCESS_KEY_ID={access_key_id}", f"OSS_SECRET_ACCESS_KEY={secret}",
            f"OSS_BUCKET={bucket}", f"OSS_ENDPOINT={endpoint}", "",
        ])
        # 出生即 600:write_text 默认 0644 先落盘再 chmod 有竞窗,密钥内容
        # 短暂对同组/其他用户可读
        fd = os.open(self._managed, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(body)

    # ---- 测通路 ----
    async def test(self) -> dict:
        """check 连通 + 上传小文本拿公开可点链接,全程结果落 last_test。"""
        try:
            chk = await self.run_cli("check")  # 退出码非零在 run_cli 内已抛
            stamp = to_display(now_utc())
            p = self._managed.parent / "probe.txt"
            p.write_text(f"open-go-work OSS 通路测试\n{stamp}\n", encoding="utf-8")
            pub = await self.run_cli("pub", str(p), "--name", "open-go-work-probe", "--ttl", "3600")
            url = next((ln.strip() for ln in pub.splitlines()
                        if ln.strip().startswith("https://")), "")
            if not url:
                raise RuntimeError(pub.strip()[:200] or "上传成功但未解析到链接")
            self.last_test = {"ok": True, "url": url, "at": stamp, "detail": chk.strip()[:200]}
            return self.last_test
        except Exception as e:
            self.last_test = {"ok": False, "url": "",
                              "at": to_display(now_utc()), "detail": str(e)[:300]}
            return self.last_test

    # ---- 安装 ----
    def install(self) -> tuple[bool, str]:
        """依赖随服务环境安装(oss2/markdown 是项目依赖,脚本随仓库):这里只核对,不再 pip。"""
        if self.installing:
            return False, "安装进行中"
        self._deps = None  # 重新探测:uv sync 后无需重启即可在设置页看到结果
        deps = self._probe_deps()
        ready = deps["cli"] and bool(deps["oss2"])
        detail = ("依赖已齐,无需安装" if ready else
                  "依赖缺失:在 apps/server 执行 uv sync 后重启服务(oss2 为项目依赖,脚本随仓库)")
        self.last_install = {"ok": ready, "at": to_display(now_utc()), "detail": detail}
        return ready, ("依赖已齐" if ready else detail)

    # ---- 内部 ----
    def resolve_cli(self) -> str | None:
        """仓库内 oss-share 脚本路径;缺失(仓库不完整)返回 None。"""
        return str(self._script) if self._script.is_file() else None

    def _probe_deps(self) -> dict:
        """依赖指纹:脚本路径 + 服务环境里的 oss2 版本(零子进程)。"""
        if self._deps is None:
            try:
                oss2_version = importlib.metadata.version("oss2")
            except importlib.metadata.PackageNotFoundError:
                oss2_version = ""
            cli = self.resolve_cli()
            self._deps = {"cli": bool(cli), "cli_path": cli or "", "oss2": oss2_version}
        return self._deps

    def _read_effective(self) -> dict:
        return _parse_env(self._managed) if self._managed.exists() else {}

    async def run_cli(self, *args: str, timeout: float = _CLI_TIMEOUT_SEC) -> str:
        """CLI 统一执行口:服务解释器跑仓库内脚本 + OSS_SHARE_ENV 指向托管文件。

        全平台只此一处拼 env:各调用方各自拼会漂移——控制台改配/轮换 AK 后
        测试照绿、业务还在用旧配置,旧 AK 失效即静默降级(账本 B1)。
        """
        cli = self.resolve_cli()
        if not cli:
            raise RuntimeError(f"oss-share 脚本缺失:{self._script}(仓库不完整?)")
        env_add = {"OSS_SHARE_ENV": str(self._managed)} if self._managed.exists() else {}
        proc = await asyncio.create_subprocess_exec(
            sys.executable, cli, *args,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
            env={**os.environ, **env_add},
        )
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except TimeoutError:
            # 超时必须收尸:不 kill 不 wait 会累积孤儿进程
            proc.kill()
            with contextlib.suppress(Exception):
                await proc.wait()
            raise RuntimeError(
                f"oss-share {args[0] if args else ''} 超时({timeout:g}s)") from None
        text = out.decode(errors="replace")
        if proc.returncode != 0:
            raise RuntimeError(text.strip()[:300] or f"退出码 {proc.returncode}")
        return text


def _parse_env(p: Path) -> dict:
    out: dict[str, str] = {}
    for ln in p.read_text(encoding="utf-8", errors="replace").splitlines():
        m = re.match(r"^([A-Z_]+)=(.*)$", ln.strip())
        if m:
            out[m.group(1)] = m.group(2)
    return out


def _mask(v: str) -> str:
    return f"{v[:6]}***{v[-4:]}" if len(v) > 12 else (v[:3] + "***" if v else "")
