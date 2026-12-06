"""Playwright 运行时管理:库版本(pip 用户级)+ 浏览器缓存(ms-playwright)。

技能脚本(one-take 等)的运行形态:系统 python3 + 用户级 site-packages
+ ms-playwright 浏览器缓存(与线上一致,不做隔离)。本管理器只做纯工程操作,
不做 AI;subprocess 全部异步,网络动作(装库/装浏览器)由上层 pw_service 包成后台任务。

通用化(2026-12-07):不再假设「/usr/bin/python3 自带 pip + apt + python3.12 路径」——
- 解释器:显式配置 > PATH 上第一个不属于本服务 venv 的 python3
- 缺 pip 自举(免 sudo):ensurepip --user -> 官方 get-pip.py --user
- PEP 668 放行走环境变量(老 pip 不认 --break-system-packages 参数会直接报错)
- 系统依赖按平台选包管理器(brew / apt-get / dnf),root 不加 sudo
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import sys
import tempfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path

_HOME = Path.home()
# 浏览器缓存目录名 → 家族(chromium_headless_shell 是 chromium 的无头件);
# 本机只认 chrome 内核,firefox/webkit 一律不养
_FAMILY = {
    "chromium": "chromium",
    "chromium_headless_shell": "chromium",
    "ffmpeg": "ffmpeg",
}
_FALLBACK_PYTHON = "/usr/bin/python3"
_GET_PIP_URL = "https://bootstrap.pypa.io/get-pip.py"
_GET_PIP_TIMEOUT_SEC = 60
# PEP 668(externally-managed)放行:环境变量而非参数——老 pip 不认识参数会报错,
# 不认识的环境变量则被忽略(Mac 自带 Python 3.9 的 pip 21 即如此)
# root 装进自己的用户目录(--user)不碰系统包:pip 的 root 警告与新版本提示只会让人误以为失败
_PIP_ENV = {
    "PIP_BREAK_SYSTEM_PACKAGES": "1",
    "PIP_ROOT_USER_ACTION": "ignore",
    "PIP_DISABLE_PIP_VERSION_CHECK": "1",
}
_PIP_PACKAGES = {"playwright": "playwright", "edge_tts": "edge-tts", "yaml": "pyyaml"}
# macOS 自带中文字体(fc-list 在 Mac 上常不存在)
_MAC_CJK_FONTS = (
    Path("/System/Library/Fonts/PingFang.ttc"),
    Path("/System/Library/Fonts/Hiragino Sans GB.ttc"),
)
_GENERIC_HINTS = {
    "ffmpeg": "用系统包管理器安装 ffmpeg",
    "noto-cjk": "安装任一中文字体(如 Noto Sans CJK)",
}


@dataclass(frozen=True)
class _PkgManager:
    """系统包管理器策略:命令前缀、是否需 root、各依赖对应的包参数。"""

    binary: str
    install: tuple[str, ...]
    needs_root: bool
    packages: dict[str, tuple[str, ...]]


# 平台 -> 候选包管理器(按顺序取第一个存在的)
_PKG_MANAGERS: dict[str, tuple[_PkgManager, ...]] = {
    "darwin": (
        _PkgManager("brew", ("brew", "install"), False,
                    {"ffmpeg": ("ffmpeg",), "noto-cjk": ("--cask", "font-noto-sans-cjk")}),
    ),
    "linux": (
        _PkgManager("apt-get", ("apt-get", "install", "-y"), True,
                    {"ffmpeg": ("ffmpeg",), "noto-cjk": ("fonts-noto-cjk",)}),
        _PkgManager("dnf", ("dnf", "install", "-y"), True,
                    {"ffmpeg": ("ffmpeg-free",), "noto-cjk": ("google-noto-sans-cjk-fonts",)}),
    ),
}


def resolve_skill_python(override: str = "") -> str:
    """技能脚本解释器:显式配置 > PATH 上第一个不属于本服务 venv 的 python3 > /usr/bin/python3。

    服务经 uv run 启动,PATH 首位是本服务 venv:技能依赖不能装进服务自己的锁定环境
    (下次 uv sync 即被清掉,还可能与服务依赖版本冲突)。
    """
    if override:
        return override
    venv_bin = (Path(sys.prefix) / "bin").resolve()
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        if not entry or Path(entry).resolve() == venv_bin:
            continue
        candidate = Path(entry) / "python3"
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return _FALLBACK_PYTHON


def default_browsers_dir() -> Path:
    """Playwright 浏览器缓存目录:PLAYWRIGHT_BROWSERS_PATH > 平台默认。"""
    explicit = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if explicit and explicit != "0":  # "0" = 装进包目录内,不走共享缓存
        return Path(explicit)
    if _platform() == "darwin":
        return _HOME / "Library" / "Caches" / "ms-playwright"
    return _HOME / ".cache" / "ms-playwright"


class PwManager:
    """库与浏览器的查询/安装/卸载;headless 约定文件读写。"""

    def __init__(self, python: str = "") -> None:
        self._cache_dir = default_browsers_dir()
        self._cfg = _HOME / ".config" / "open-go-work" / "pw.json"
        # 库与浏览器用同一个解释器环境(技能脚本同款,非服务 venv)
        self._py = resolve_skill_python(python)
        # playwright 库的版本清单(当前引用哪些 revision 的唯一真相);
        # None = 按实际安装位置懒解析(不再写死 python3.12 用户目录)
        self._drivers_json: Path | None = None
        self._drivers_resolved: Path | None = None

    def _used_revisions(self) -> set[str]:
        """当前库实际引用的 revision 集合(browsers.json 是唯一真相)。"""
        path = self._drivers_json or self._resolve_drivers_json()
        if path is None:
            return set()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return {b["revision"] for b in data.get("browsers", [])
                    if "chromium" in b.get("name", "")}
        except Exception:
            return set()

    def _resolve_drivers_json(self) -> Path | None:
        if self._drivers_resolved is None:
            try:
                out = _run_sync([self._py, "-c", "import os, playwright; "
                                 "print(os.path.dirname(playwright.__file__))"])
            except Exception:  # 解释器不存在/超时:按「未装」处理,状态页不因此 500
                return None
            lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
            candidate = Path(lines[-1]) / "driver" / "package" / "browsers.json" if lines else None
            self._drivers_resolved = candidate if candidate and candidate.is_file() else None
        return self._drivers_resolved

    def stale_revisions(self) -> list[dict]:
        """已装但当前库不再引用的 revision(升级残留,可安全删除)。"""
        used = self._used_revisions()
        out = []
        for b in self.browser_status():
            if b["family"] != "chromium":
                continue
            for rev in b["revisions"]:
                if rev not in used:
                    out.append({"name": b["name"], "revision": rev,
                                "size_mb": round(b["size_mb"] / len(b["revisions"]), 1)})
        return out

    # ---- 库(pip 用户级) ----------------------------------------------
    def current(self) -> str:
        """playwright 库版本;未装返回空串。"""
        try:
            return _parse_version(_run_sync([self._py, "-m", "playwright", "--version"]))
        except Exception:
            return ""

    def lib_versions(self) -> list[str]:
        """pip 可用版本列表(新→旧);失败空列表。"""
        try:
            r = _run_sync([self._py, "-m", "pip", "index", "versions", "playwright"])
        except Exception:
            return []
        m = re.search(r"Available versions:\s*(.+)", r)
        if not m:
            return []
        return [v.strip() for v in m.group(1).split(",") if v.strip()]

    async def install_lib(self, version: str = "") -> str:
        """pip 装/升降级用户级 playwright;空版本=最新。返回命令输出尾部。"""
        log = await self._ensure_pip()
        args = [self._py, "-m", "pip", "install", "--user", "-q"]
        # 包名与 -U 必须是两个参数:拼一起 pip 报 Invalid requirement
        args.append(f"playwright=={version}") if version else args.extend(
            ["playwright", "-U"])
        log.append(await _run_async(args, env=_PIP_ENV))
        self._drivers_resolved = None  # 库变了,revision 清单重新解析
        return "\n".join(log)[-2000:]

    async def _ensure_pip(self) -> list[str]:
        """缺 pip 自举(免 sudo):ensurepip --user -> 官方 get-pip.py --user。返回过程日志。

        Debian/Ubuntu 的系统 python 默认不带 pip 且禁用 ensurepip,
        get-pip.py 是 PyPA 官方的通用自举脚本。
        """
        if self._has_pip():
            return []
        log = [await _run_async([self._py, "-m", "ensurepip", "--user"], env=_PIP_ENV)]
        if self._has_pip():
            return log
        script = await asyncio.to_thread(_download_get_pip)
        log.append(await _run_async([self._py, str(script), "--user"], env=_PIP_ENV))
        if self._has_pip():
            return log
        raise RuntimeError(
            f"{self._py} 缺少 pip,ensurepip 与 get-pip.py 自举均失败;"
            f"请手动安装 pip(如 Debian/Ubuntu:sudo apt-get install -y python3-pip)"
            f"后重试。过程:{' | '.join(x.strip()[-200:] for x in log)}")

    def _has_pip(self) -> bool:
        return _run_ok([self._py, "-m", "pip", "--version"])

    # ---- 浏览器(ms-playwright 缓存) -----------------------------------
    def browser_status(self) -> list[dict]:
        """扫描缓存:各已装件 {name, family, revisions, size_mb}。"""
        out: list[dict] = []
        if not self._cache_dir.is_dir():
            return out
        groups: dict[str, list[str]] = {}
        for d in sorted(self._cache_dir.iterdir()):
            if not d.is_dir():
                continue
            m = re.match(r"^(.+?)-(\d+)$", d.name)
            if not m:
                continue
            groups.setdefault(m.group(1), []).append(m.group(2))
        for name, revs in groups.items():
            size = sum(
                _dir_mb(self._cache_dir / f"{name}-{r}") for r in revs)
            out.append({
                "name": name,
                "family": _FAMILY.get(name, name),
                "revisions": revs,
                "size_mb": round(size, 1),
            })
        return out

    async def install_browser(self, browser: str, with_deps: bool) -> str:
        args = [self._py, "-m", "playwright", "install", browser]
        if with_deps:
            args.append("--with-deps")
        return await _run_async(args)

    def uninstall_browser(self, name: str, revision: str) -> bool:
        d = self._cache_dir / f"{name}-{revision}"
        if not d.is_dir():
            return False
        shutil.rmtree(d, ignore_errors=True)
        return True

    # ---- headless 约定(技能脚本读) ------------------------------------
    def get_headless(self) -> bool:
        try:
            return bool(json.loads(self._cfg.read_text(encoding="utf-8"))["headless"])
        except Exception:
            return True  # 缺省无头:服务器无显示器

    def set_headless(self, v: bool) -> None:
        self._cfg.parent.mkdir(parents=True, exist_ok=True)
        self._cfg.write_text(
            json.dumps({"headless": bool(v)}), encoding="utf-8")

    # ---- one-take 技能依赖(检测 + 补齐) --------------------------------
    def deps_status(self) -> list[dict]:
        """one-take 演示视频生产线的依赖体检:python 库 / ffmpeg / CJK 字体。"""
        out = []
        for mod, label in (("playwright", "playwright 库"),
                           ("edge_tts", "edge-tts 配音"),
                           ("yaml", "pyyaml 分镜解析")):
            r = _run_ok([self._py, "-c", f"import {mod}"])
            out.append({"name": mod, "label": label, "kind": "pip",
                        "ok": r, "hint": ""})
        out.append({"name": "ffmpeg", "label": "ffmpeg 音视频", "kind": "system",
                    "ok": _which_path("ffmpeg") is not None, "hint": _manual_hint("ffmpeg")})
        out.append({"name": "noto-cjk", "label": "中文字体(字幕)", "kind": "system",
                    "ok": _has_cjk_font(), "hint": _manual_hint("noto-cjk")})
        return out

    async def install_deps(self, names: list[str]) -> str:
        """补齐:pip 类装用户级(缺 pip 先自举);系统类按平台包管理器装,无权限回手动命令。"""
        st = {d["name"]: d for d in self.deps_status()}
        log: list[str] = []
        need_pip = [_PIP_PACKAGES[n] for n in names
                    if n in _PIP_PACKAGES and n in st and not st[n]["ok"]]
        if need_pip:
            log += await self._ensure_pip()
            log.append(await _run_async(
                [self._py, "-m", "pip", "install", "--user", *need_pip], env=_PIP_ENV))
        for n in names:
            d = st.get(n)
            if d and d["kind"] == "system" and not d["ok"]:
                log.append(await _install_system(n))
        return "\n".join(log)[-1500:] or "全部依赖已就绪"


# ---- 系统依赖 ------------------------------------------------------------
def _detect_pkg_manager() -> _PkgManager | None:
    candidates = _PKG_MANAGERS.get(_platform(), ())
    return next((m for m in candidates if _which_path(m.binary)), None)


def _system_argv(dep: str) -> list[str] | None:
    """可直接执行的安装命令;需 root 却既非 root 又无 sudo 时返回 None。"""
    manager = _detect_pkg_manager()
    if manager is None:
        return None
    argv = [*manager.install, *manager.packages[dep]]
    if manager.needs_root and not _is_root():
        if not _which_path("sudo"):
            return None
        argv = ["sudo", "-n", *argv]  # -n 非交互:要密码即失败,不卡住后台任务
    return argv


def _manual_hint(dep: str) -> str:
    manager = _detect_pkg_manager()
    if manager is None:
        return _GENERIC_HINTS[dep]
    sudo = "sudo " if manager.needs_root and not _is_root() else ""
    return sudo + " ".join([*manager.install, *manager.packages[dep]])


async def _install_system(dep: str) -> str:
    argv = _system_argv(dep)
    if argv is None:
        return f"[{dep}] 无法自动安装,请手动执行:{_manual_hint(dep)}"
    out = await _run_async(argv)
    return f"[{dep}] {out[-400:] or '(无输出)'}(若失败请手动执行:{_manual_hint(dep)})"


def _has_cjk_font() -> bool:
    if any(p.exists() for p in _MAC_CJK_FONTS):
        return True
    if not _which_path("fc-list"):
        return False
    # fc-list 查无匹配也返回 0:必须看输出是否非空,不能只看退出码
    return bool(_run_sync(["fc-list", ":lang=zh"]).strip())


def _download_get_pip() -> Path:
    dst = Path(tempfile.gettempdir()) / "ogw-get-pip.py"
    try:
        with urllib.request.urlopen(_GET_PIP_URL, timeout=_GET_PIP_TIMEOUT_SEC) as resp:
            dst.write_bytes(resp.read())
    except OSError as e:
        raise RuntimeError(f"下载 {_GET_PIP_URL} 失败:{e}") from e
    return dst


# ---- 小工具 ------------------------------------------------------------
def _parse_version(s: str) -> str:
    m = re.search(r"(\d+\.\d+\.\d+)", s or "")
    return m.group(1) if m else ""


def _run_sync(args: list[str]) -> str:
    import subprocess

    r = subprocess.run(args, capture_output=True, text=True, timeout=30)
    return (r.stdout or "") + (r.stderr or "")


async def _run_async(args: list[str], env: dict[str, str] | None = None) -> str:
    p = await asyncio.create_subprocess_exec(
        *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
        env={**os.environ, **env} if env else None)
    out, _ = await p.communicate()
    return (out or b"").decode(errors="replace")[-2000:]


def _dir_mb(p: Path) -> float:
    total = 0
    for f in p.rglob("*"):
        try:
            if f.is_file():
                total += f.stat().st_size
        except OSError:
            pass
    return total / 1024 / 1024


def _platform() -> str:
    return sys.platform


def _which_path(bin_name: str) -> str | None:
    return shutil.which(bin_name)


def _is_root() -> bool:
    return hasattr(os, "geteuid") and os.geteuid() == 0


def _run_ok(args: list[str]) -> bool:
    import subprocess

    try:
        return subprocess.run(args, capture_output=True, timeout=15).returncode == 0
    except Exception:
        return False
