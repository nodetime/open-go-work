#!/usr/bin/env python3
"""open-go-work 本地一键启动:依赖检查 / 准备 / 启停 / 模型写入。

    ./ogw check            只读体检(工具链、docker、端口、模型清单)
    ./ogw setup            装依赖 + 生成密钥 + 写应用 .env + 构建前端(幂等)
    ./ogw up [--dev]       setup -> 起网关栈 -> 起应用 -> 写入模型 -> 体检
    ./ogw models           models.toml 改完后热更新(不重启)
    ./ogw restart          只重启应用(改了 .env / 后端代码)
    ./ogw down [--purge]   停应用 + 停网关栈(--purge 连网关库数据一起删)
    ./ogw status | logs [app|gateway|db|web]

只用标准库(新机 uv sync 前就要能跑)。纯逻辑在 stack_lib.py。
"""
from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import NoReturn

sys.path.insert(0, str(Path(__file__).resolve().parent))
from stack_lib import (
    MIN_PYTHON,
    REQUIREMENTS,
    ConfigError,
    ModelSpec,
    Requirement,
    app_env_defaults,
    ensure_secrets,
    format_version,
    merge_app_env,
    parse_models,
    parse_version,
    read_env_file,
    render_env_file,
)

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parent.parent
SERVER = PROJECT / "apps" / "server"
WEB = PROJECT / "apps" / "web"
STATE = HERE / ".state"
SECRETS_FILE = STATE / "secrets.env"
MODELS_FILE = HERE / "models.toml"
MODELS_EXAMPLE = HERE / "models.example.toml"
APP_ENV = SERVER / ".env"

APP_PORT = int(os.environ.get("OGW_LOCAL_APP_PORT", "8300"))
GW_PORT = int(os.environ.get("OGW_LOCAL_GW_PORT", "4000"))
WEB_DEV_PORT = 5199  # vite.config.ts 代理约定
COMPOSE_PROJECT = "ogw-local"
CONTAINERS = ("ogw-litellm", "ogw-gw-pg")
GATEWAY_READY_SEC = 180  # 首次启动 litellm 要跑 prisma 迁移,较慢
APP_READY_SEC = 60
Verdict = Callable[[bool, str, str], None]  # (是否通过, 通过文案, 失败文案)


# ---------------------------------------------------------------- 输出
def info(msg: str) -> None:
    print(f"[INFO] {msg}")


def passed(msg: str) -> None:
    print(f"\033[32m[PASS]\033[0m {msg}")


def warn(msg: str) -> None:
    print(f"\033[33m[WARN]\033[0m {msg}")


def die(msg: str) -> NoReturn:
    print(f"\033[31m[FAIL]\033[0m {msg}")
    sys.exit(1)


def step(msg: str) -> None:
    print(f"\n\033[1m=== {msg}\033[0m")


def run(cmd: list[str], *, cwd: Path | None = None, capture: bool = False) -> str:
    """执行命令,失败即带命令与输出尾部退出。"""
    result = subprocess.run(cmd, cwd=cwd, text=True, capture_output=capture, check=False)
    if result.returncode != 0:
        tail = ((result.stderr or "") + (result.stdout or "")).strip()[-800:] if capture else ""
        die(f"命令失败({result.returncode}):{' '.join(cmd)}\n{tail}")
    return (result.stdout or "").strip() if capture else ""


# ---------------------------------------------------------------- 探测
def find_tool(name: str) -> str | None:
    candidates = [shutil.which(name), str(Path.home() / ".local" / "bin" / name)]
    nvm = sorted((Path.home() / ".nvm" / "versions" / "node").glob(f"*/bin/{name}"))
    candidates += [str(p) for p in nvm[-1:]]
    return next((c for c in candidates if c and Path(c).exists()), None)


def require_tool(name: str) -> str:
    return find_tool(name) or die(f"缺 {name},先跑 ./ogw check")


def port_open(port: int) -> bool:
    with socket.socket() as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def http_get(url: str, headers: dict[str, str] | None = None, timeout: float = 5) -> tuple[int, str]:
    request = urllib.request.Request(url, headers=headers or {})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")
    except (urllib.error.URLError, OSError):
        return 0, ""


def wait_http(url: str, seconds: int, label: str) -> None:
    deadline = time.time() + seconds
    while time.time() < deadline:
        status, _ = http_get(url, timeout=3)
        if 200 <= status < 500:
            passed(f"{label} 就绪({url})")
            return
        time.sleep(2)
    die(f"{label} {seconds}s 内未就绪:{url}\n  排查:./ogw logs {'gateway' if 'liveliness' in url else 'app'}")


def compose(*args: str, capture: bool = False) -> str:
    base = ["docker", "compose", "-p", COMPOSE_PROJECT, "--env-file", str(SECRETS_FILE),
            "-f", str(HERE / "compose.yaml")]
    return run(base + list(args), cwd=HERE, capture=capture)


def app_pid() -> int | None:
    pid_file = STATE / "app.pid"
    if not pid_file.exists():
        return None
    pid = int(pid_file.read_text().strip() or 0)
    try:
        os.kill(pid, 0)
    except (ProcessLookupError, PermissionError):
        pid_file.unlink(missing_ok=True)
        return None
    return pid


# ---------------------------------------------------------------- check
def cmd_check(_: argparse.Namespace) -> bool:
    """只读体检;返回是否全部通过(up 前置复用)。"""
    step("依赖与环境检查")
    problems: list[str] = []

    def verdict(ok: bool, good: str, bad: str) -> None:
        (passed if ok else warn)(good if ok else bad)
        if not ok:
            problems.append(bad)

    verdict(sys.version_info >= MIN_PYTHON, f"python {sys.version.split()[0]}",
            f"python 需 >= {format_version(MIN_PYTHON)}:请经仓库根 ./ogw 启动(uv 自动提供)")
    for req in REQUIREMENTS:
        _check_requirement(req, verdict)
    npm = find_tool("npm")
    verdict(bool(npm), f"npm: {npm}", "缺 npm:随 Node.js 一起安装")
    docker_ok = bool(shutil.which("docker")) and subprocess.run(
        ["docker", "info"], capture_output=True, check=False).returncode == 0
    verdict(docker_ok, "docker daemon 可用", "docker 不可用:安装 Docker 并启动 daemon(WSL 可用 Docker Desktop 集成)")
    if docker_ok:
        has_compose = subprocess.run(["docker", "compose", "version"], capture_output=True,
                                     check=False).returncode == 0
        verdict(has_compose, "docker compose v2", "缺 docker compose v2 插件")
        _check_foreign_containers(verdict)
    _check_ports(verdict)
    _check_models(verdict)
    if problems:
        warn(f"{len(problems)} 项未通过,见上")
    else:
        passed("全部通过")
    return not problems


def _check_requirement(req: Requirement, verdict: Verdict) -> None:
    """存在 + 最低版本;不满足时给出用途与安装命令(与根 README「环境要求」同源)。"""
    path = find_tool(req.tool)
    if not path:
        verdict(False, "", f"缺 {req.tool}({req.purpose}):{req.install}")
        return
    try:
        result = subprocess.run([path, "--version"], capture_output=True, text=True,
                                check=False, timeout=30)
        version = parse_version(result.stdout + result.stderr)
    except (OSError, subprocess.TimeoutExpired) as e:
        verdict(False, "", f"{req.tool} 无法执行({e}):{req.install}")
        return
    need = format_version(req.minimum)
    verdict(version >= req.minimum, f"{req.tool} {format_version(version)}",
            f"{req.tool} 版本 {format_version(version) or '未知'} 低于 {need}:{req.install}")


def _check_foreign_containers(verdict: Verdict) -> None:
    for name in CONTAINERS:
        label = subprocess.run(
            ["docker", "inspect", "-f", '{{index .Config.Labels "com.docker.compose.project"}}', name],
            capture_output=True, text=True, check=False)
        foreign = label.returncode == 0 and label.stdout.strip() != COMPOSE_PROJECT
        verdict(not foreign, f"容器名 {name} 可用", f"已有非本栈容器 {name}:先 docker rm -f {name} 或改名")


def _check_ports(verdict: Verdict) -> None:
    ours_gw = subprocess.run(["docker", "inspect", "ogw-litellm"], capture_output=True,
                             check=False).returncode == 0 if shutil.which("docker") else False
    gw_busy = port_open(GW_PORT) and not ours_gw
    verdict(not gw_busy, f"网关端口 {GW_PORT} 可用", f"端口 {GW_PORT} 被其他程序占用(OGW_LOCAL_GW_PORT 可改)")
    app_busy = port_open(APP_PORT) and app_pid() is None
    verdict(not app_busy, f"应用端口 {APP_PORT} 可用",
            f"端口 {APP_PORT} 被非本脚本进程占用:lsof -i :{APP_PORT} 后结束它")


def _check_models(verdict: Verdict) -> None:
    if not MODELS_FILE.exists():
        verdict(False, "", f"缺 models.toml:cp {MODELS_EXAMPLE.name} models.toml 后填 api_key")
        return
    try:
        parsed = parse_models(MODELS_FILE.read_text(encoding="utf-8"))
    except ConfigError as e:
        verdict(False, "", str(e))
        return
    if parsed.skipped:
        warn(f"api_key 为空已跳过:{', '.join(parsed.skipped)}")
    verdict(bool(parsed.models), f"models.toml:{len(parsed.models)} 个模型可用",
            "models.toml 里没有填了 api_key 的模型")


# ---------------------------------------------------------------- setup
def cmd_setup(args: argparse.Namespace) -> None:
    STATE.mkdir(exist_ok=True)
    step("密钥(.state/secrets.env,幂等不换)")
    secrets_map = ensure_secrets(read_env_file(SECRETS_FILE))
    SECRETS_FILE.write_text(render_env_file(secrets_map), encoding="utf-8")
    SECRETS_FILE.chmod(0o600)
    passed("网关 master key / 网关库密码 / 管理台 key 就绪")

    step("应用配置(apps/server/.env 托管区)")
    _write_app_env(secrets_map)

    if not MODELS_FILE.exists():
        shutil.copy(MODELS_EXAMPLE, MODELS_FILE)
        warn(f"已生成 {MODELS_FILE.relative_to(PROJECT.parent)},请填 api_key 后再 ./ogw up")

    step("后端依赖(uv sync)")
    uv = require_tool("uv")
    run([uv, "sync", "--group", "dev"], cwd=SERVER)
    passed("apps/server/.venv 就绪")

    step("前端依赖与构建")
    npm = require_tool("npm")
    if not (WEB / "node_modules").exists():
        run([npm, "ci"], cwd=WEB)
    if args.rebuild or not (WEB / "dist" / "index.html").exists():
        run([npm, "run", "build"], cwd=WEB)
        passed("apps/web/dist 已构建(应用 8300 端口直接托管)")
    else:
        passed("apps/web/dist 已存在(前端改了用 ./ogw up --rebuild 或 --dev)")

    step("网关镜像")
    # 只在本地缺镜像时拉:无条件 pull 每次都要连 registry 核对,慢网络下白等几分钟
    images = compose("config", "--images", capture=True).split()
    missing = [img for img in images if subprocess.run(
        ["docker", "image", "inspect", img], capture_output=True, check=False).returncode != 0]
    if missing:
        info(f"首次拉取(LiteLLM 镜像约 1.5GB,耐心等):{', '.join(missing)}")
        compose("pull")
    passed("镜像就绪")


def _write_app_env(secrets_map: dict[str, str]) -> None:
    current = APP_ENV.read_text(encoding="utf-8") if APP_ENV.exists() else ""
    defaults = app_env_defaults(current)
    if defaults:
        current = current.rstrip("\n") + "\n" + "".join(f"{k}={v}\n" for k, v in defaults.items())
    managed = {
        "OGW_GATEWAY_MODE": "external",
        "OGW_GATEWAY_URL": f"http://127.0.0.1:{GW_PORT}",
        "OGW_GATEWAY_KEY": secrets_map["LITELLM_MASTER_KEY"],
        "OGW_ADMIN_KEY": secrets_map["OGW_ADMIN_KEY"],
        # 设置页「重启服务」:非 systemd 托管,由应用 setsid 延迟回调本脚本
        "OGW_RESTART_CMD": f"{shlex.quote(sys.executable)} {shlex.quote(str(HERE / 'ogw.py'))} restart",
    }
    APP_ENV.write_text(merge_app_env(current, managed), encoding="utf-8")
    APP_ENV.chmod(0o600)
    passed("网关 external 模式 + 管理台 key 已写入(区块外的个人配置原样保留)")


# ---------------------------------------------------------------- up / down
def cmd_up(args: argparse.Namespace) -> None:
    cmd_setup(args)
    if not cmd_check(args):
        die("体检未通过,按上面提示处理后重跑 ./ogw up")

    step("网关栈(postgres + litellm)")
    compose("up", "-d")
    wait_http(f"http://127.0.0.1:{GW_PORT}/health/liveliness", GATEWAY_READY_SEC, "LiteLLM 网关")

    step("应用(FastAPI)")
    _start_app()
    sync_models()
    if args.dev:
        _start_web_dev()
    _print_doctor()
    _print_access(args.dev)


def _start_app() -> None:
    if app_pid():
        info("应用已在运行,重启以加载最新 .env 与代码")
        _stop_app()
    uv = require_tool("uv")
    log = (STATE / "app.log").open("ab")
    proc = subprocess.Popen(
        [uv, "run", "uvicorn", "--app-dir", "src", "main:app",
         "--host", os.environ.get("OGW_LOCAL_HOST", "0.0.0.0"), "--port", str(APP_PORT),
         "--log-config", "uvicorn-logcfg.json"],
        cwd=SERVER, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    (STATE / "app.pid").write_text(str(proc.pid))
    wait_http(f"http://127.0.0.1:{APP_PORT}/health", APP_READY_SEC, "应用")


def _start_web_dev() -> None:
    step("前端开发服务(vite 热更新)")
    if port_open(WEB_DEV_PORT):
        info(f"{WEB_DEV_PORT} 已有服务,跳过")
        return
    npm = require_tool("npm")
    log = (STATE / "web.log").open("ab")
    proc = subprocess.Popen([npm, "run", "dev", "--", "--port", str(WEB_DEV_PORT)],
                            cwd=WEB, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    (STATE / "web.pid").write_text(str(proc.pid))
    wait_http(f"http://127.0.0.1:{WEB_DEV_PORT}/", 30, "vite")


def _stop_pidfile(name: str) -> None:
    pid_file = STATE / f"{name}.pid"
    if not pid_file.exists():
        return
    pid = int(pid_file.read_text().strip() or 0)
    try:
        os.killpg(pid, signal.SIGTERM)  # start_new_session:整组收(uv -> uvicorn)
        for _ in range(30):
            os.kill(pid, 0)
            time.sleep(0.5)
        os.killpg(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    pid_file.unlink(missing_ok=True)
    passed(f"{name} 已停止")


def _stop_app() -> None:
    _stop_pidfile("app")


def cmd_restart(_: argparse.Namespace) -> None:
    """只重启应用(加载新 .env / 新代码);设置页「重启服务」也走这里。"""
    step("重启应用")
    _start_app()


def cmd_down(args: argparse.Namespace) -> None:
    step("停止")
    _stop_pidfile("web")
    _stop_app()
    if SECRETS_FILE.exists():
        compose("down", *(["-v"] if args.purge else []))
        passed("网关栈已停止(网关库数据已删除)" if args.purge else "网关栈已停止(数据保留)")


# ---------------------------------------------------------------- 模型
def _admin_headers() -> dict[str, str]:
    key = read_env_file(SECRETS_FILE).get("OGW_ADMIN_KEY", "")
    return {"X-Admin-Key": key, "Content-Type": "application/json"}


def _api(method: str, path: str, body: dict[str, object] | None = None) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(f"http://127.0.0.1:{APP_PORT}{path}", data=data,
                                     method=method, headers=_admin_headers())
    try:
        with urllib.request.urlopen(request, timeout=60) as resp:
            return json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as e:
        die(f"{method} {path} -> {e.code}:{e.read().decode('utf-8', 'replace')[:300]}")
    return {}


def sync_models() -> None:
    step("写入模型(models.toml -> model_config -> 网关 DB)")
    try:
        parsed = parse_models(MODELS_FILE.read_text(encoding="utf-8"))
    except (ConfigError, FileNotFoundError) as e:
        die(str(e))
    existing = {m["alias"]: m["id"] for m in _api("GET", "/api/models").get("models", [])}
    for spec in parsed.models:
        _upsert_model(spec, existing.get(spec.alias))
    report = _api("POST", "/api/gateway/sync")
    failed = report.get("failed") or []
    if failed:
        warn(f"网关同步失败:{', '.join(failed)}(./ogw logs gateway 排查)")
    else:
        passed(f"网关同步完成:{json.dumps(report, ensure_ascii=False)}")


def _upsert_model(spec: ModelSpec, model_id: int | None) -> None:
    if model_id is None:
        _api("POST", "/api/models", spec.create_payload())
        passed(f"新增模型 {spec.alias}")
    else:
        _api("PATCH", f"/api/models/{model_id}", spec.patch_payload())
        passed(f"更新模型 {spec.alias}")


def cmd_models(_: argparse.Namespace) -> None:
    if not app_pid():
        die("应用没在运行,先 ./ogw up")
    sync_models()


# ---------------------------------------------------------------- status / logs
def _print_doctor() -> None:
    step("应用体检(/api/system/doctor)")
    status, body = http_get(f"http://127.0.0.1:{APP_PORT}/api/system/doctor", _admin_headers())
    if status != 200:
        warn(f"体检接口 {status}")
        return
    for item in json.loads(body).get("items", []):
        (passed if item["ok"] else warn)(f"{item['name']}:{item['detail']}")


def _print_access(dev: bool) -> None:
    env = read_env_file(APP_ENV)
    step("访问")
    dev_hint = f"   (开发热更新 http://localhost:{WEB_DEV_PORT})" if dev else ""
    print(f"  页面    http://localhost:{APP_PORT}{dev_hint}")
    print(f"  账号    {env.get('OGW_ADMIN_USER', 'admin')} / {env.get('OGW_ADMIN_PASSWORD', 'admin1234')}"
          "(改密码:apps/server/.env 托管区以外)")
    print("  停止    ./ogw down        日志 ./ogw logs app|gateway")


def cmd_status(_: argparse.Namespace) -> None:
    step("进程")
    pid = app_pid()
    (passed if pid else warn)(f"应用 pid={pid}" if pid else "应用未运行")
    if shutil.which("docker"):
        print(run(["docker", "ps", "-a", "--filter", f"label=com.docker.compose.project={COMPOSE_PROJECT}",
                   "--format", "table {{.Names}}\t{{.Status}}\t{{.Ports}}"], capture=True))
    if pid:
        _print_doctor()


def cmd_logs(args: argparse.Namespace) -> None:
    files = {"app": STATE / "app.log", "web": STATE / "web.log"}
    if args.target in files:
        os.execvp("tail", ["tail", "-n", "200", "-f", str(files[args.target])])
    os.execvp("docker", ["docker", "logs", "-f", "--tail", "200",
                         "ogw-litellm" if args.target == "gateway" else "ogw-gw-pg"])


def main() -> None:
    parser = argparse.ArgumentParser(prog="ogw", description="open-go-work 本地一键启动")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check", help="只读体检")
    for name in ("setup", "up"):
        p = sub.add_parser(name, help="准备环境" if name == "setup" else "一键启动")
        p.add_argument("--rebuild", action="store_true", help="强制重新构建前端")
        if name == "up":
            p.add_argument("--dev", action="store_true", help="同时起 vite 热更新(5199)")
    sub.add_parser("models", help="models.toml 热更新")
    sub.add_parser("restart", help="只重启应用")
    down = sub.add_parser("down", help="停止")
    down.add_argument("--purge", action="store_true", help="同时删除网关库数据卷")
    sub.add_parser("status", help="运行状态")
    logs = sub.add_parser("logs", help="跟日志")
    logs.add_argument("target", nargs="?", default="app", choices=["app", "gateway", "db", "web"])
    args = parser.parse_args()
    handlers = {"check": cmd_check, "setup": cmd_setup, "up": cmd_up, "models": cmd_models, "restart": cmd_restart,
                "down": cmd_down, "status": cmd_status, "logs": cmd_logs}
    if handlers[args.cmd](args) is False:  # 仅 check 有返回值:未通过时退出码非零,便于脚本串联
        sys.exit(1)


if __name__ == "__main__":
    main()
