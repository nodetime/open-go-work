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

    def _ev_to_msg(ev: Any) -> dict[str, Any] | None:
        """单行 → 对话消息;过滤规则与历史实现逐条一致(防行为漂移)。"""
        if not isinstance(ev, dict) or ev.get("isMeta"):
            return None
        role = ev.get("type")
        if role not in ("user", "assistant"):
            return None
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
            return None  # 纯工具调用/工具结果的轮次不进对话流
        return {"role": role, "text": text, "ts": ev.get("timestamp", "")}

    # 12-05 审计优化:原实现全量 read_text + 全解析再取尾 limit 条——
    # 生产最大转录 91.5MB,每请求 2.2s(92% 的接口耗时)。转录是 append-only
    # JSONL,改尾部按块倒读:攒够 limit 条有效消息即停,结果反转回正序。
    # 残段纪律:每轮拼接 tail=早块+旧头残段,只处理「首个换行~末个换行」
    # 之间的完整行区;块首不完整行(其开头在更早字节)留在残段等下轮拼接
    # ——首版把它当整行消费掉,跨块行永久丢失(等价性对照实测丢 17 条)。
    CHUNK = 1 << 16  # 64KB/块
    out: list[dict[str, Any]] = []
    size = f.stat().st_size
    with f.open("rb") as fh:
        tail = b""
        pos = size
        while pos > 0 and len(out) < limit:
            step = min(CHUNK, pos)
            pos -= step
            fh.seek(pos)
            tail = fh.read(step) + tail
            fl = tail.find(b"\n")  # 首个换行:之前的是头残段(与更早块拼)
            if fl < 0:
                continue  # 整段无完整行(超长行),继续回搬
            ll = tail.rfind(b"\n")  # 末个换行:之后的是尾残段(已含在头残段语义外)
            seg = tail[fl + 1 : ll + 1]  # 全完整行区(两侧都贴着换行)
            for line in reversed(seg.splitlines()):
                try:
                    ev = json.loads(line)
                except (json.JSONDecodeError, UnicodeDecodeError):
                    continue  # 坏行/残行(写入中)与原实现同弃
                msg = _ev_to_msg(ev)
                if msg is not None:
                    out.append(msg)
                    if len(out) >= limit:
                        break
            tail = tail[: fl + 1]  # 头残段(以换行收尾),下轮与更早块拼接
        head = tail.rstrip(b"\n")  # 循环外:文件首行(前面再无换行)
        if pos == 0 and head and len(out) < limit:
            try:
                msg = _ev_to_msg(json.loads(head))
                if msg is not None:
                    out.append(msg)
            except (json.JSONDecodeError, UnicodeDecodeError):
                pass
    out.reverse()
    return out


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
