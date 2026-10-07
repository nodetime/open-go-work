#!/usr/bin/env python3
"""CC 项目级 hook(ADR-003 二期):PostToolUse(Workflow/Agent)→ 唤醒服务 watcher。

单源本体:各项目 .claude/hooks/ 下是指向本文件的符号链接(只读);
升级只改本文件,全部项目即时生效(零拷贝零漂移)。
密钥运行时读服务 .env——hook 命令行与项目文件零密钥。
纪律:join 限时(本机回环正常毫秒级,最坏 2.5s,CC hook timeout 5s 内)。
"""
from __future__ import annotations

import json
import sys
import threading
import urllib.request
from datetime import datetime
from pathlib import Path

ENV_PATH = Path(__file__).resolve().parents[1] / ".env"
HOOK_URL = "http://127.0.0.1:8300/api/internal/workflow-events"
TRACE = Path("/tmp/wf-hook.log")  # 通道留痕:hooks 失效可第一时间发现


def _fire(sid: str, key: str) -> None:
    try:
        req = urllib.request.Request(
            HOOK_URL,
            data=json.dumps({"session_id": sid}).encode(),
            headers={"X-Admin-Key": key, "Content-Type": "application/json"},
        )
        urllib.request.urlopen(req, timeout=2)
    except Exception:
        pass  # 唤醒失败由轮询兜底(ADR-003 D5),hook 绝不报错卡 CC


def _admin_key() -> str:
    try:
        for ln in ENV_PATH.read_text(encoding="utf-8").splitlines():
            if ln.startswith("WXROT_ADMIN_KEY="):
                return ln.split("=", 1)[1].strip()
    except OSError:
        pass
    return ""


def main() -> None:
    try:
        sid = str(json.loads(sys.stdin.read() or "{}").get("session_id") or "")
    except json.JSONDecodeError:
        sid = ""
    key = _admin_key()
    if not (sid and key):
        return
    try:
        with TRACE.open("a", encoding="utf-8") as f:
            f.write(f"{datetime.now():%F %T} sid={sid[:8]}\n")
    except OSError:
        pass
    t = threading.Thread(target=_fire, args=(sid, key))
    t.start()
    t.join(timeout=2.5)  # 等 POST 落地但不恋战(阻塞 hook 会卡 CC 工具循环)


if __name__ == "__main__":
    main()
