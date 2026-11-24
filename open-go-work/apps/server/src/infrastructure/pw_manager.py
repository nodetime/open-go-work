"""Playwright 运行时管理:库版本(pip 用户级)+ 浏览器缓存(ms-playwright)。

技能脚本(one-take/wxshot 等)的运行形态:/usr/bin/python3 + 用户级
site-packages(~/.local)+ ~/.cache/ms-playwright 浏览器缓存。本管理器
只做纯工程操作,不做 AI;subprocess 全部异步,网络动作(装库/装浏览器)
由上层 pw_service 包成后台任务。
"""
from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

_HOME = Path.home()
# 浏览器缓存目录名 → 家族(chromium_headless_shell 是 chromium 的无头件);
# 本机只认 chrome 内核,firefox/webkit 一律不养
_FAMILY = {
    "chromium": "chromium",
    "chromium_headless_shell": "chromium",
    "ffmpeg": "ffmpeg",
}


class PwManager:
    """库与浏览器的查询/安装/卸载;headless 约定文件读写。"""

    def __init__(self) -> None:
        self._cache_dir = _HOME / ".cache" / "ms-playwright"
        self._cfg = _HOME / ".config" / "open-go-work" / "pw.json"
        # 库与浏览器用同一个解释器环境(技能脚本同款,非 venv)
        self._py = "/usr/bin/python3"
        # playwright 库的版本清单(当前引用哪些 revision 的唯一真相)
        self._drivers_json = (Path("~/.local/lib/python3.12/site-packages"
                                   "/playwright/driver/package/browsers.json")
                              .expanduser())

    def _used_revisions(self) -> set[str]:
        """当前库实际引用的 revision 集合(browsers.json 是唯一真相)。"""
        try:
            data = json.loads(self._drivers_json.read_text(encoding="utf-8"))
            return {b["revision"] for b in data.get("browsers", [])
                    if "chromium" in b.get("name", "")}
        except Exception:
            return set()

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
        args = [self._py, "-m", "pip", "install", "--user",
                "--break-system-packages", "-q"]
        # 包名与 -U 必须是两个参数:拼一起 pip 报 Invalid requirement
        args.append(f"playwright=={version}") if version else args.extend(
            ["playwright", "-U"])
        return await _run_async(args)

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
        import shutil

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
                    "ok": _which("ffmpeg"), "hint": "sudo apt install -y ffmpeg"})
        cjk = any((_HOME / p).exists() for p in (
            ".local/share/fonts", )) or _run_ok(
            ["fc-list", ":lang=zh"]) or (_HOME / ".fonts").exists()
        out.append({"name": "noto-cjk", "label": "中文字体(字幕)", "kind": "system",
                    "ok": cjk, "hint": "sudo apt install -y fonts-noto-cjk"})
        return out

    async def install_deps(self, names: list[str]) -> str:
        """补齐:pip 类装用户级;系统类试 sudo -n 非交互,失败回手动命令。"""
        st = {d["name"]: d for d in self.deps_status()}
        log: list[str] = []
        pip_names = {"playwright": "playwright", "edge_tts": "edge-tts", "yaml": "pyyaml"}
        need_pip = [pip_names[n] for n in names if n in pip_names and not st[n]["ok"]]
        if need_pip:
            log.append(await _run_async(
                [self._py, "-m", "pip", "install", "--user",
                 "--break-system-packages", *need_pip]))
        for n in names:
            d = st.get(n)
            if d and d["kind"] == "system" and not d["ok"]:
                pkg = "ffmpeg" if n == "ffmpeg" else "fonts-noto-cjk"
                r = await _run_async(
                    ["sudo", "-n", "apt-get", "install", "-y", pkg])
                log.append(f"[{pkg}] {r[-400:] or '(无输出,sudo -n 可能无权限)'}")
        return "\n".join(log)[-1500:] or "全部依赖已就绪"



# ---- 小工具 ------------------------------------------------------------
def _parse_version(s: str) -> str:
    m = re.search(r"(\d+\.\d+\.\d+)", s or "")
    return m.group(1) if m else ""


def _run_sync(args: list[str]) -> str:
    import subprocess

    r = subprocess.run(args, capture_output=True, text=True, timeout=30)
    return (r.stdout or "") + (r.stderr or "")


async def _run_async(args: list[str]) -> str:
    p = await asyncio.create_subprocess_exec(
        *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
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


def _which(bin_name: str) -> bool:
    import shutil

    return shutil.which(bin_name) is not None


def _run_ok(args: list[str]) -> bool:
    import subprocess

    try:
        return subprocess.run(args, capture_output=True, timeout=15).returncode == 0
    except Exception:
        return False
