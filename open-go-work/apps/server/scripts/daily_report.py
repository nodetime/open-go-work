#!/usr/bin/env python3
"""每日晨报:收集系统与服务状态,经 open-go-work 通道推送到管理员微信。

用法: 手动跑一次验收  python3 scripts/daily_report.py
      crontab 每日 09:00(见 README 或脚本尾部注释)
凭据: 从同目录 ../.env 读 OGW_ADMIN_KEY,不硬编码。
"""
from __future__ import annotations

import json
import subprocess
import time
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

BASE = "http://127.0.0.1:8300"
TO = "o9cq80z6rZeUw7qPJF1SqhEMKUvk@im.wechat"  # 管理员(项目属主)的 iLink sender


def _env(key: str) -> str:
    for line in (Path(__file__).resolve().parent.parent / ".env").read_text().splitlines():
        if line.startswith(f"{key}="):
            return line.split("=", 1)[1].strip()
    return ""


def _sh(cmd: list[str]) -> str:
    """本机探针:输出异常时给占位(机器指标缺席不许打断晨报)。"""
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=10).stdout.strip()
    except Exception:
        return "?"


SEND_RETRIES = ((0, 5), (1, 15), (2, 30))  # (第几次重试前等待秒): 吞掉服务重启窗口


def collect() -> str:
    now = datetime.now()
    try:  # 探针输出形状异常(容器/精简系统)给占位,不打断晨报
        mem = _sh(["free", "-h"]).splitlines()[1].split()[1:4]  # total used free
        disk = _sh(["df", "-h", "/"]).splitlines()[1].split()
        disk_used, disk_pct = disk[2], disk[4]
        load1 = _sh(["cat", "/proc/loadavg"]).split()[0]
    except Exception:
        mem, disk_used, disk_pct, load1 = ["?", "?"], "?", "?", "?"

    status, projects = {}, 0
    try:
        req = urllib.request.Request(f"{BASE}/api/status", headers={"X-Admin-Key": _env("OGW_ADMIN_KEY")})
        status = json.loads(urllib.request.urlopen(req, timeout=5).read())
        req2 = urllib.request.Request(f"{BASE}/api/projects", headers={"X-Admin-Key": _env("OGW_ADMIN_KEY")})
        projects = len(json.loads(urllib.request.urlopen(req2, timeout=5).read()))
    except Exception as e:  # noqa: BLE001 - 状态拿不到也要发得出报告
        return f"☀️ 晨报 {now:%m-%d %H:%M}\n⚠️ open-go-work 状态获取失败: {e}"

    s = status.get("stats", {})
    lines = [
        f"☀️ open-go-work 晨报 · {now:%Y-%m-%d %A}",
        "",
        f"🤖 服务:{status.get('state')} · bot {'在线' if status.get('logged_in') else '掉线!'} · 运行 {int(status.get('uptime_sec', 0) // 3600)}h",
        f"💬 累计:收到 {s.get('received', 0)} / 回复 {s.get('replied', 0)} / 失败 {s.get('failed', 0)}",
        f"📁 项目 {projects} 个 · 队列 {status.get('queue_size', 0)}",
        "",
        f"🖥️ 机器:内存 {mem[1]}/{mem[0]} · 磁盘 {disk_used}({disk_pct}) · 负载 {load1}",
    ]
    if status.get("last_error"):
        lines.append(f"⚠️ last_error: {status['last_error'][:60]}")
    lines.append("\n(数据来自本机探针,回复任意消息可与我对话)")
    return "\n".join(lines)


def send(text: str) -> None:
    """推送(带重试):晨报常撞服务重启窗口(graceful 120s 排干),
    三次递增重试吞掉抖动;全败才抛(退出 1 → 定时任务告警,语义正确)。"""
    key = _env("OGW_ADMIN_KEY")
    qs = urllib.parse.urlencode({"to": TO, "text": text})
    last: Exception | None = None
    for attempt, wait in SEND_RETRIES:
        if wait:
            time.sleep(wait)
        req = urllib.request.Request(
            f"{BASE}/api/send?{qs}", method="POST", headers={"X-Admin-Key": key}
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                print(r.read().decode())
            return
        except Exception as e:  # noqa: BLE001 - 重试后仍失败才上抛告警
            last = e
    raise RuntimeError(f"晨报推送三次重试均失败:{last}")


if __name__ == "__main__":
    report = collect()
    print(report)
    send(report)

# crontab(每日 09:00):
# 0 9 * * * /usr/bin/python3 /home/admin/workspace/tech-research/open-go-work/apps/server/scripts/daily_report.py >> /tmp/open-go-work-daily.log 2>&1
