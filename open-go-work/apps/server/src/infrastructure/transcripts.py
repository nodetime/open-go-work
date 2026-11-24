"""CC 会话转录读取:~/.claude/projects/**/<session_id>.jsonl → 消息对。

微信链路与 Web 对话共用同一 session(--resume 续接),转录文件是
唯一的完整历史源——Web 端恢复对话上下文从这里取,双端视角统一。
只读不改;解析失败的行跳过,保证脏数据不阻断接口。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

__all__ = ["delete_transcript", "read_history"]


def _find_transcript(session_id: str, root: Path) -> Path | None:
    """转录按工作区目录分存,直接按 session 文件名全局搜,不猜编码规则。"""
    if not root.is_dir():
        return None
    # P1-2:我们管理的会话只落 -work-pN 目录(与 usage 扫描同判据),先
    # 一层直查免全树递归(树大会到数百 ms);miss 再全树兜底防规则漂移
    hits = list(root.glob(f"*-work-*/{session_id}.jsonl"))
    if not hits:
        hits = list(root.glob(f"**/{session_id}.jsonl"))
    return hits[0] if hits else None


def read_history(
    session_id: str, limit: int = 60, *, root: Path | None = None
) -> list[dict[str, Any]]:
    """取一个会话最近的消息对:[{role: user|assistant, text, ts}]。"""
    base = root or Path.home() / ".claude" / "projects"
    f = _find_transcript(session_id, base)
    if f is None:
        return []
    out: list[dict[str, Any]] = []
    for line in f.read_text(errors="replace").splitlines():
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(ev, dict) or ev.get("isMeta"):
            continue
        role = ev.get("type")
        if role not in ("user", "assistant"):
            continue
        content = (ev.get("message") or {}).get("content")
        texts: list[str] = []
        if isinstance(content, str):
            texts.append(content)
        elif isinstance(content, list):
            for block in content:
                if isinstance(block, dict) and block.get("type") == "text":
                    texts.append(block.get("text", ""))
        text = "\n".join(t for t in texts if t).strip()
        if not text:
            continue  # 纯工具调用/工具结果的轮次不进对话流
        out.append({"role": role, "text": text, "ts": ev.get("timestamp", "")})
    return out[-limit:]


def delete_transcript(session_id: str, *, root: Path | None = None) -> bool:
    """删除会话转录文件(管理台删除线的全清段):找到即删,返回是否删到。

    找不到不算错——转录可能从未生成(未开轮)或已被清理;
    删除失败(权限等)抛错交调用方决定,静默会留幽灵文件。
    """
    base = root or Path.home() / ".claude" / "projects"
    f = _find_transcript(session_id, base)
    if f is None:
        return False
    f.unlink()
    return True
