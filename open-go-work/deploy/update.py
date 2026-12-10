#!/usr/bin/env python3
"""open-go-work 升级发版:pull → 网关门禁 → 依赖 → 构建 → 迁移 → restart → 验证关卡。

验证铁律(与部署纪律同源,固化进脚本):
  restart 后必须 build 指纹 == 目标 commit 且 /health 200——
  is-active 不算数;失败自动吐 journal 尾部免二次排查。
  迁移先于 restart:新代码起手就要的列,旧库给不出(2026-10-17
  615f49c 发版漏跑 e011,turn_event 落库断 3 分钟,实案)。
发版一体化(ADR-014):②b 网关就绪门禁——external 模式网关不健康拒绝
  发版;⑦ 加网关 state=running 断言。应用与 LLM 网关一起上,谁不健康都不算发成。
用法:python3 deploy/update.py [--skip-pull]
"""
from __future__ import annotations

import ast
import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import (  # noqa: E402
    SERVER, WEB, admin_key, fail, http_json, ok, port_open, run, step, warn,
)

PORT = 8300
# 重启前等在途任务排空的上限:线上 unit 的优雅关停只有数秒,重启即打断在跑的 CC 轮
IDLE_WAIT_SEC = int(os.environ.get("OGW_DEPLOY_IDLE_WAIT_SEC", "600"))
_IDLE_POLL_SEC = 10


def target_commit() -> str:
    root = Path(__file__).resolve().parent.parent
    out = run(["git", "-C", str(root), "rev-parse", "HEAD"], capture=True)
    return (out or "")[:7]


def journal_tail(n: int = 25) -> str:
    try:
        r = subprocess.run(
            ["journalctl", "--user", "-u", "open-go-work", "-n", str(n),
             "--no-pager", "-o", "cat"],
            capture_output=True, text=True, check=False,
        )
        return r.stdout
    except Exception:
        return "(journalctl 不可用)"


def node_bundle() -> None:
    """构建节点运行包(一键接入用)。只告警不拦发版:它不是应用启动的前提。

    不走 run():run 失败时 sys.exit,会把整个发版终止。"""
    step("④c 节点运行包(一键接入用;失败只告警)")
    try:
        subprocess.run(
            [sys.executable, str(Path(__file__).resolve().parent / "node_bundle.py")], check=True,
        )
    except (subprocess.CalledProcessError, OSError) as error:
        warn(f"节点运行包未构建,一键接入暂不可用(手动接入不受影响): {error}")


def migrate() -> None:
    step("⑤ 数据库迁移(alembic upgrade head——schema 先于新代码就位)")
    run(["uv", "run", "alembic", "upgrade", "head"], check=True, cwd=str(SERVER))


def _gw_env() -> tuple[str, str]:
    """读 server/.env 的网关 mode/url(不读不打印 key)。"""
    mode, url = "", ""
    p = SERVER / ".env"
    if p.exists():
        for line in p.read_text().splitlines():
            if line.startswith("OGW_GATEWAY_MODE="):
                mode = line.split("=", 1)[1].strip()
            elif line.startswith("OGW_GATEWAY_URL="):
                url = line.split("=", 1)[1].strip()
    return mode or "local", url.rstrip("/")


def _probe(url: str, tries: int = 3, timeout: float = 5.0) -> bool:
    import urllib.request
    for _ in range(tries):
        try:
            with urllib.request.urlopen(f"{url}/health/liveliness",
                                        timeout=timeout) as r:
                if r.status == 200:
                    return True
        except Exception:
            time.sleep(3)
    return False


def gateway_preflight() -> tuple[str, str]:
    """②b 网关就绪门禁(发版一体化,ADR-014):应用与 LLM 网关绑定发版——
    external 网关不健康则中止(砍降级后网关挂=CC 全链路挂,发上去即事故);
    local 是回滚通道,只提示不强拦。返回 (mode, url) 供 ⑦ 后置复用。"""
    step("②b 网关就绪门禁(发版一体化:应用 × LLM 网关一起上)")
    mode, url = _gw_env()
    if mode != "external":
        warn(f"mode={mode}:网关由应用内拉起,前置门禁跳过(以 ⑦ 后置验证为准)")
        return mode, url
    if not url:
        fail("OGW_GATEWAY_MODE=external 但 OGW_GATEWAY_URL 为空——先补配置再发版")
    if _probe(url):
        ok(f"外部网关就绪:{url}")
    else:
        fail(f"外部网关未就绪({url}/health/liveliness 3 次不通),拒绝发版:"
             "一体化语义下网关不可用=CC 全链路不可用,先恢复网关再发")
    return mode, url


def platform_packs() -> tuple[str, ...]:
    """内置常驻插件清单:单一来源是 claude_runner.PLATFORM_PACKS(ast 读源码,不 import 服务代码)。"""
    src = (SERVER / "src" / "infrastructure" / "claude_runner.py").read_text(encoding="utf-8")
    for node in ast.walk(ast.parse(src)):
        if (isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name)
                and node.target.id == "PLATFORM_PACKS" and node.value is not None):
            return tuple(ast.literal_eval(node.value))
    return ()


def wait_idle(timeout_sec: int = IDLE_WAIT_SEC, poll_sec: int = _IDLE_POLL_SEC) -> bool:
    """重启前等在途任务排空;服务不可达视为无任务。超时返回 False,由调用方告警后继续发版。"""
    hdr = {"X-Admin-Key": admin_key()} if admin_key() else {}
    deadline = time.monotonic() + timeout_sec
    while True:
        status = http_json(f"http://127.0.0.1:{PORT}/api/im-busy", headers=hdr, timeout=5.0)
        if not status or not status.get("busy"):
            return True
        if time.monotonic() >= deadline:
            return False
        running = sum(1 for r in status.get("running", []) if r.get("running"))
        warn(f"有 {running} 个在途任务,等待排空(最多 {timeout_sec}s)")
        time.sleep(poll_sec)


def smoke() -> None:
    """⑧ 功能自检(只报告不拦截):平台能力逐项过一遍,结果进 journal,发版复核直接看这里。"""
    step("⑧ 功能自检(OSS 依赖 / 内置插件 / 平台命令 / 体检;只报告不拦截)")
    base = f"http://127.0.0.1:{PORT}"
    hdr = {"X-Admin-Key": admin_key()} if admin_key() else {}
    deps = (http_json(f"{base}/api/oss/status", headers=hdr, timeout=8.0) or {}).get("deps", {})
    _report(bool(deps.get("cli") and deps.get("oss2")),
            f"oss-share 依赖:脚本{'在' if deps.get('cli') else '缺'},oss2 {deps.get('oss2') or '缺'}")
    for name in platform_packs():
        root = SERVER / "packs" / name
        manifest = root / ".claude-plugin" / "plugin.json"
        _report(manifest.is_file(), f"内置插件包 {name}")
        for skill in sorted(p.name for p in root.glob("skills/*") if p.is_dir()):
            _report((root / "skills" / skill / "SKILL.md").is_file(),
                    f"内置插件 {name}/{skill}")
    _report(os.access(SERVER / "bin" / "oss-share", os.X_OK), "平台命令 bin/oss-share 可执行")
    doctor = http_json(f"{base}/api/system/doctor", headers=hdr, timeout=15.0) or {}
    for item in doctor.get("items", []):
        _report(bool(item.get("ok")), f"体检 {item.get('name')}:{item.get('detail')}")


def _report(passed: bool, msg: str) -> None:
    (ok if passed else warn)(msg)


def verify(expected: str, gw_mode: str = "local", gw_url: str = "") -> None:
    step("⑦ 验证关卡(指纹 + health + 网关 state;is-active 不算数)")
    base = f"http://127.0.0.1:{PORT}"
    hdr = {"X-Admin-Key": admin_key()} if admin_key() else {}
    for i in range(20):  # 最多等 60s 起稳
        if port_open(PORT):
            health = http_json(f"{base}/health")
            build = http_json(f"{base}/api/build", headers=hdr)
            if health and build and build.get("commit", "").startswith(expected):
                ok(f"上线确认:build {build['commit'][:7]} == {expected},health OK")
                if gw_mode == "external":
                    models = http_json(f"{base}/api/models", headers=hdr, timeout=8.0)
                    state = (models or {}).get("gateway", {}).get("state", "?")
                    if state == "running":
                        ok(f"网关一体化确认:external state=running({gw_url})")
                    else:
                        fail(f"应用就绪但网关 state={state}(期望 running)——"
                             f"检查 {gw_url} 可达性后 POST /api/gateway/start,"
                             "CC 链路在网关 running 前不可用(不降级,ADR-014 D2)")
                else:
                    warn("local 模式:网关 state 不做强验证(回滚通道)")
                return
        time.sleep(3)
    fail(f"验证未通过(60s):期望指纹 {expected}\n--- journal 尾部 ---\n{journal_tail()}")


def main() -> None:
    root = Path(__file__).resolve().parent.parent
    step("⓪ 依赖前置(缺则自动装,幂等)")
    import deps

    deps.ensure_uv()
    deps.ensure_node()
    if "--skip-pull" not in sys.argv:
        step("① 拉取最新代码")
        run(["git", "-C", str(root), "pull", "--ff-only"])
    expected = target_commit()
    step(f"② 目标版本:{expected}")
    gw_mode, gw_url = gateway_preflight()
    step("③ 后端依赖(uv sync;gateway extra 必带——uv 精确同步,漏了会把 litellm 卸掉)")
    run(["uv", "sync", "--group", "dev", "--extra", "gateway"],
        check=True, cwd=str(SERVER))
    step("④ 前端构建")
    run(["npm", "run", "build", "--prefix", str(WEB)], check=True)
    node_bundle()
    migrate()
    step("⑥a 等在途任务排空(重启会打断在跑的 CC 轮)")
    if wait_idle():
        ok("无在途任务")
    else:
        warn(f"{IDLE_WAIT_SEC}s 内未排空,继续发版:被打断的轮次会标为已中断,用户重发即可")
    step("⑥ 重启服务(优雅关停时长以 unit 的 --timeout-graceful-shutdown 为准)")
    run(["systemctl", "--user", "restart", "open-go-work"])
    verify(expected, gw_mode, gw_url)
    smoke()


if __name__ == "__main__":
    main()
