"""站点运行器:systemd user unit 模板实例化(ADR-013 §2,零新依赖)。

每个站点一个 transient unit(open-go-work-site-p{project_id}-{name}.service):
生成 unit 到 ~/.config/systemd/user/ → daemon-reload → systemctl --user
启停。Restart=on-failure 崩溃自动拉起;stdout/stderr append 到项目
sites/logs/<name>.log。systemctl 交互带 XDG_RUNTIME_DIR 回填(服务进程
常缺,连不上 user bus 全线挂——deploy/_common 同款教训)。

容器化路线落地后换 compose 实现,DB 模型与本协议通用(二期)。
"""
from __future__ import annotations

import os
import socket
import subprocess
import urllib.error
import urllib.request
from pathlib import Path

from modules.site.domain.site import Site, SiteStartError

UNIT_TPL = """[Unit]
Description=open-go-work site p{pid}-{name}
After=network.target

[Service]
Type=simple
WorkingDirectory={workdir}
ExecStart=/bin/sh -c "exec {cmd}"
Environment=OGW_SERVE_IP={serve_ip}
Environment=PORT={port}
Environment=OGW_PORT={port}
Environment=PATH={path}
Restart=on-failure
RestartSec=3
StandardOutput=append:{log}
StandardError=append:{log}

[Install]
WantedBy=default.target
"""

_PROBE_TIMEOUT_SEC = 2.0
_NO_SYSTEMD_HINT = (
    "本机没有 systemctl:站点发布依赖 systemd user 实例"
    "(WSL 在 /etc/wsl.conf 的 [boot] 段设 systemd=true 后 wsl --shutdown 重启)")


def _subprocess_env() -> dict[str, str]:
    """systemctl --user 连 user bus 需要 XDG_RUNTIME_DIR;服务进程/SSH/cron
    常缺,缺则回填 /run/user/<uid>(deploy/_common._subprocess_env 同款)。"""
    env = dict(os.environ)
    if not env.get("XDG_RUNTIME_DIR"):
        runtime = f"/run/user/{os.getuid()}"
        if Path(runtime).is_dir():
            env["XDG_RUNTIME_DIR"] = runtime
    return env


def _sh_quote(cmd: str) -> str:
    """cmd 是自由文本(node index.js / ./main / python -m http.server 4700):
    嵌进 systemd 双引号段,转义 \\ " % 三个会破坏 unit 语法/配置的字符。"""
    return cmd.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%")

def _unit_path_env() -> str:
    """unit 内进程的 PATH:补 nvm node 与 ~/.local/bin(systemd 默认极瘦,
    nvm 装的 node 在 systemd 环境直接找不到——2026-11-21 验收实案)。"""
    import glob

    dirs = ["/usr/local/bin", str(Path.home() / ".local/bin")]
    dirs += sorted(glob.glob(str(Path.home() / ".nvm/versions/node/*/bin")),
                   reverse=True)
    dirs += ["/usr/bin", "/bin"]
    return ":".join(d for d in dirs if Path(d).is_dir())



class SystemdSiteRunner:
    """SiteRunner 端口的 systemd user 实现;unit_dir 可注入(测试/容器内自检)。"""

    def __init__(self, *, unit_dir: Path | None = None, serve_ip: str = "0.0.0.0") -> None:
        self._unit_dir = unit_dir or (Path.home() / ".config" / "systemd" / "user")
        self._serve_ip = serve_ip  # v1 直连默认 0.0.0.0,暴露面由防火墙兜底

    # ---- unit 组装 ----
    def unit_name(self, site: Site) -> str:
        return f"open-go-work-site-p{site.project_id}-{site.name}.service"

    def unit_path(self, site: Site) -> Path:
        return self._unit_dir / self.unit_name(site)

    def render_unit(self, site: Site, cwd: str) -> str:
        """unit 文本:工作目录 = 项目根/dir;日志 = 项目根/sites/logs/<name>.log;
        分配端口经 PORT/OGW_PORT 环境变量交给站点进程(命令未带端口的也能取)。"""
        root = Path(cwd).resolve()
        log_dir = root / "sites" / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        return UNIT_TPL.format(
            pid=site.project_id, name=site.name,
            workdir=root / site.dir,
            cmd=_sh_quote(site.cmd),
            serve_ip=self._serve_ip,
            path=_unit_path_env(),
            port=site.port if site.port is not None else 0,
            log=log_dir / f"{site.name}.log",
        )

    # ---- 生命周期 ----
    def start(self, site: Site, *, cwd: str) -> None:
        unit = self.unit_path(site)
        unit.parent.mkdir(parents=True, exist_ok=True)
        unit.write_text(self.render_unit(site, cwd), encoding="utf-8")
        self._systemctl("daemon-reload", check=False)
        r = self._systemctl("start", self.unit_name(site), check=False)
        if r.returncode != 0:
            raise SiteStartError(
                f"systemctl start 失败({r.returncode}):{(r.stderr or '').strip()[:300]}")

    def stop(self, site: Site, *, cwd: str) -> None:
        # 幂等:unit 未加载/已停都算到达目标态,失败不炸(pause/删除链路容忍)
        self._systemctl("stop", self.unit_name(site), check=False)

    def is_active(self, site: Site, *, cwd: str) -> bool:
        r = self._systemctl("is-active", self.unit_name(site), check=False)
        return (r.stdout or "").strip() == "active"

    # ---- 系统级探活原语 ----
    def port_bindable(self, port: int, bind_ip: str = "0.0.0.0") -> bool:
        """仲裁第二查:一次性 bind 试占(关即还),防登记段外的程序占港。

        试占必须带 SO_REUSEADDR——与真实服务(node/nginx)listen 语义对齐:
        TIME_WAIT 残留(暂停杀进程时 server 主动关 keep-alive 连接所留,存活
        60s)不是活人占用,放行;活跃 LISTEN 照样 EADDRINUSE 拦下。
        2026-11-22 实案:暂停→60s 内恢复,裸 socket 撞 TIME_WAIT 误报冲突。"""
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.settimeout(1.0)
            try:
                s.bind((bind_ip, port))
            except OSError:
                return False
        return True

    def probe(self, site: Site, *, cwd: str) -> bool:
        """TCP 连通 + HTTP GET /(ADR §3.3):任何 HTTP 状态码都算活(dev server
        常对 / 回 404);非 HTTP 服务退纯 TCP 判定;两者都不通 = False。"""
        port = site.port
        if port is None:
            return False
        host = "127.0.0.1" if self._serve_ip in ("0.0.0.0", "::", "") else self._serve_ip
        try:
            with urllib.request.urlopen(
                f"http://{host}:{port}/", timeout=_PROBE_TIMEOUT_SEC
            ):
                return True  # 拿到任何响应头即链路通
        except urllib.error.HTTPError:
            return True  # 4xx/5xx 也是服务在应答
        except Exception:
            return self._tcp_ok(host, port)

    @staticmethod
    def _tcp_ok(host: str, port: int) -> bool:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(_PROBE_TIMEOUT_SEC)
            return s.connect_ex((host, port)) == 0

    # ---- systemctl 封装 ----
    def _systemctl(self, *args: str, check: bool = False):
        argv = ["systemctl", "--user", *args]
        try:
            return subprocess.run(
                argv, check=check, capture_output=True, text=True, env=_subprocess_env(),
            )
        except FileNotFoundError:
            # 无 systemd 的机器(容器/未开 systemd 的 WSL):折成失败结果走既有
            # 降级路径——start 抛 SiteStartError 带指引,stop/is_active 不炸
            return subprocess.CompletedProcess(argv, 127, "", _NO_SYSTEMD_HINT)
