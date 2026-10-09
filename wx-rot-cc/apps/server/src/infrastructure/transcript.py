"""CC 转录定位与截断:rewind 的文件面(纯函数,不碰池/DB)。"""
import json
import time
from pathlib import Path


def transcript_path(cwd: Path, sid: str) -> Path:
    home = Path.home()
    key = str(Path(cwd).resolve()).replace("/", "-")
    return home / ".claude/projects" / key / f"{sid}.jsonl"


def _is_human(d: dict) -> bool:
    return (
        d.get("type") == "user"
        and isinstance(d.get("message", {}).get("content"), str)
        and not d.get("isSidechain")
    )


def _is_reply(d: dict) -> bool:
    """assistant 的文本回复行(区别于 tool_use 等结构化行)。"""
    return d.get("type") == "assistant" and isinstance(
        d.get("message", {}).get("content"), str
    )


def count_user_turns(p: Path) -> int:
    n = 0
    for line in p.read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            n += _is_human(d)
    return n


def truncate_before_nth_user(p: Path, n: int) -> int:
    """截到第 n 个人类 user 行之前,只留干净问答对;返回保留行数。

    语义(以测试为准):保留前 n-1 轮的「人类提问 + assistant 文本回复」,
    丢弃 tool_use / tool_result / 侧链等结构化行,避免留下孤儿工具行。
    先整文件备份为 .rewind-<ts>.bak,同前缀 bak 只留最新 3 份。
    """
    lines = p.read_text(encoding="utf-8").splitlines()
    bak = p.with_name(f"{p.stem}.rewind-{int(time.time())}.bak")
    bak.write_text("\n".join(lines) + "\n", encoding="utf-8")
    old = sorted(p.parent.glob(f"{p.stem}.rewind-*.bak"))
    for b in old[:-3]:
        b.unlink(missing_ok=True)
    seen, keep = 0, []
    for line in lines:
        if line.strip():
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                d = {}
            if _is_human(d):
                seen += 1
                if seen == n:
                    break
                keep.append(line)
            elif _is_reply(d):
                keep.append(line)
            # 其余(tool_result/tool_use/侧链/坏行)一律丢弃
    p.write_text("\n".join(keep) + "\n", encoding="utf-8")
    return len(keep)
