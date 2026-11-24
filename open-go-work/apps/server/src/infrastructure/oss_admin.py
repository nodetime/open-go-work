"""OSS 能力管理:设置页的检测/配置/测通路闭环(SaaS 化基建)。

配置真源:~/.config/oss-share/env(AK/SK/bucket/endpoint 四变量,600 权限)。
Sharer 调 oss-share 时显式传 OSS_SHARE_ENV 指向它——优先级确定,
不被 skill 目录内嵌 .env 掩盖;接管前若 skill 侧已有配置,status
如实显示来源,首次保存即完成接管。
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import site
import subprocess
from pathlib import Path

from domain.timeutil import now_utc, to_display

logger = logging.getLogger(__name__)

# oss2 依赖所在的用户站点:动态取(升级 python 不再多处齐漏),oss_share 同源引用
USER_SITE = Path(site.getusersitepackages())

_KEYS = ("OSS_ACCESS_KEY_ID", "OSS_SECRET_ACCESS_KEY", "OSS_BUCKET", "OSS_ENDPOINT")

# 配置值白名单:防换行伪造额外 env 行 / 引号空格与 dotenv 解析漂移
_VALUE_RE = re.compile(r"^[A-Za-z0-9_.:+/-]{1,512}$")


class OssAdmin:
    def __init__(self, managed_env: Path | None = None, cli: str = "oss-share") -> None:
        self._managed = managed_env or (
            Path.home() / ".config" / "oss-share" / "env"
        )
        self._cli = cli
        self.last_test: dict | None = None
        self.last_install: dict | None = None
        self.installing = False
        self._bg: list[asyncio.Task] = []  # 后台任务强引用,防 GC(对齐 CCVersionService)
        self._deps: dict | None = None  # 探测缓存(路径/版本不变进程生命周期)

    # ---- 检测 ----
    def status(self) -> dict:
        cfg = self._read_effective()
        return {
            "deps": self._probe_deps(),
            "config": {
                "configured": all(cfg.get(k) for k in _KEYS),
                "key_id": _mask(cfg.get("OSS_ACCESS_KEY_ID", "")),
                "bucket": cfg.get("OSS_BUCKET", ""),
                "endpoint": cfg.get("OSS_ENDPOINT", ""),
                "managed": self._managed.exists(),
            },
            "last_test": self.last_test,
            "installing": self.installing,
            "last_install": self.last_install,
        }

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
        """启动后台安装缺失依赖;进行中拒绝并发。"""
        if self.installing:
            return False, "安装进行中"
        deps = self._probe_deps()
        if deps["cli"] and deps["oss2"]:
            self.last_install = {"ok": True, "at": to_display(now_utc()),
                                 "detail": "依赖已齐,无需安装"}
            return True, "依赖已齐"
        self.installing = True
        self._bg.append(asyncio.get_running_loop().create_task(self._do_install()))
        return True, "安装已启动"

    async def _do_install(self) -> None:
        """编排:补缺(oss2/CLI 各自抛错)→ 重验 → 步骤与结果全留痕。"""
        steps: list[str] = []
        try:
            if not self._probe_deps()["oss2"]:
                await self._install_oss2(steps)
            if not self._probe_deps()["cli"]:
                self._link_cli(steps)
            final = self._probe_deps()
            ok = final["cli"] and bool(final["oss2"])
            self.last_install = {
                "ok": ok, "at": to_display(now_utc()),
                "detail": "; ".join(steps) + (
                    f" → 验证: cli={'✓' if final['cli'] else '✗'} "
                    f"oss2={final['oss2'] or '✗'}"
                ),
            }
        except Exception as e:
            self.last_install = {"ok": False, "at": to_display(now_utc()),
                                 "detail": "; ".join(steps) + f" 失败: {str(e)[:200]}"}
        finally:
            self.installing = False

    async def _install_oss2(self, steps: list[str]) -> None:
        """pip 装进用户站点(--user,不动系统;PEP 668 管制已绕)。

        异步子进程:同步 subprocess.run 在事件循环里执行,pip 下载分钟级
        会冻结整个服务(全部端点 + 微信入口停摆)。
        """
        proc = await asyncio.create_subprocess_exec(
            "pip3", "install", "--user", "--break-system-packages",
            "--quiet", "oss2",
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        try:
            _, err = await asyncio.wait_for(proc.communicate(), timeout=300)
        except TimeoutError:
            proc.kill()
            raise RuntimeError("pip 安装 oss2 超时(300s),已终止") from None
        err_text = err.decode(errors="replace")
        steps.append(f"pip oss2: {'ok' if proc.returncode == 0 else err_text[:150]}")
        if proc.returncode != 0:
            raise RuntimeError(f"pip 安装 oss2 失败: {err_text[:200]}")
        self._deps = None  # 清探测缓存,重探生效

    def _link_cli(self, steps: list[str]) -> None:
        """从 skill 脚本源建符号链接到 ~/.local/bin。"""
        src = Path.home() / ".claude" / "skills" / "oss-share" / "scripts" / "oss-share.py"
        if not src.is_file():
            raise RuntimeError(
                "CLI 源不存在:~/.claude/skills/oss-share/scripts/oss-share.py "
                "(请先安装 oss-share skill 或联系管理员)"
            )
        dst_dir = Path.home() / ".local" / "bin"
        dst_dir.mkdir(parents=True, exist_ok=True)
        dst = dst_dir / "oss-share"
        if dst.exists() or dst.is_symlink():
            dst.unlink()
        dst.symlink_to(src)
        src.chmod(0o755)
        steps.append(f"CLI 链接: {dst} -> {src}")
        self._deps = None

    # ---- 内部 ----
    def resolve_cli(self) -> str | None:
        """CLI 绝对路径:服务进程 PATH 不含 ~/.local/bin(systemd 注入的
        PATH 很短),裸名必炸——按常见落点显式解析。"""
        candidates = [
            Path.home() / ".local" / "bin" / self._cli,
            Path("/usr/local/bin") / self._cli,
            Path("/usr/bin") / self._cli,
        ]
        for c in candidates:
            if c.is_file():
                return str(c)
        try:
            r = subprocess.run(["which", self._cli], capture_output=True,
                               text=True, timeout=5)
            return r.stdout.strip() or None
        except (TimeoutError, FileNotFoundError):
            return None

    def _probe_deps(self) -> dict:
        """依赖指纹:CLI 绝对路径 + oss2 库版本(文件系统探测,零子进程)。"""
        if self._deps is None:
            import re as _re
            cli = self.resolve_cli()
            oss2 = ""
            for d in USER_SITE.glob("oss2-*.dist-info"):
                m = _re.search(r"oss2-(.+)\.dist-info", d.name)
                if m:
                    oss2 = m.group(1)
            self._deps = {"cli": bool(cli), "cli_path": cli or "", "oss2": oss2}
        return self._deps

    def _read_effective(self) -> dict:
        """与 oss-share 同优先级:管理文件 → skill 内嵌 → 全局兜底。"""
        skill_env = Path.home() / ".claude" / "skills" / "oss-share" / "scripts" / ".env"
        for p in (self._managed, skill_env):
            if p.exists():
                return _parse_env(p)
        return {}

    async def run_cli(self, *args: str) -> str:
        """CLI 统一执行口:OSS_SHARE_ENV 指向管理文件 + PYTHONPATH 前置注入。

        sharer(业务分享)与 test(控制台测通路)共用此口——两处各自拼
        env 会漂移:控制台改配/轮换 AK 后测试照绿、业务还在用旧配置,
        旧 AK 失效即静默降级截断且无告警(账本 B1)。
        """
        cli = self.resolve_cli()
        if not cli:
            raise RuntimeError(f"找不到 {self._cli} CLI(已按 ~/.local/bin 等落点解析)")
        env_add: dict[str, str] = {}
        if self._managed.exists():
            env_add["OSS_SHARE_ENV"] = str(self._managed)  # 显式指路,优先级确定
        # 系统 python 默认不认 ~/.local/lib(用户站点被禁):oss2 依赖必须显式注入
        if USER_SITE.is_dir():
            env_add["PYTHONPATH"] = (
                f"{USER_SITE}:{os.environ.get('PYTHONPATH', '')}".rstrip(":")
            )
        proc = await asyncio.create_subprocess_exec(
            cli, *args,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
            env={**os.environ, **env_add},
        )
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=60)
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

