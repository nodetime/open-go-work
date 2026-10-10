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


def nth_user_text(p: Path, n: int) -> str:
    """第 n 个真人类 user 行的原文(message.content);越界/缺失返回 ""。

    rewind 的文本锚定面:截断前校验「事件轮号指向的行」确实是那条消息,
    防失败轮(prompt 已落账、转录未写行)造成的轮号-转录错位静默截错。
    """
    seen = 0
    for line in p.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            d = json.loads(line)
        except json.JSONDecodeError:
            continue
        if _is_human(d):
            seen += 1
            if seen == n:
                return d["message"]["content"]
    return ""


def truncate_before_nth_user(p: Path, n: int) -> int:
    """原样截断到第 n 个人类 user 行之前,返回保留行数。

    语义:保留第 n 个真人类 user 行之前的全部行(tool_use/tool_result/
    侧链等一律原样保留,不过滤),与 CC 官方 rewind/fork 的截文件方式一致,
    保证 --resume 时 assistant 的 tool_use 与 tool_result 配对完整。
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
    p.write_text("\n".join(keep) + "\n", encoding="utf-8")
    return len(keep)


def find_user_by_text(p: Path, anchor: str) -> int:
    """按文本定位真人类行序号(1 起);找不到 0;同文多条取最后一个。

    anchor 去空白取前 24 字做子串匹配(与回滚锚定同口径)——
    转录行可能带包装,子串方向:anchor 片段 in 行原文。
    """
    key = "".join(anchor.split())[:24]
    if not key:
        return 0
    hit, n = 0, 0
    for line in p.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            d = json.loads(line)
        except json.JSONDecodeError:
            continue
        if _is_human(d):
            n += 1
            content = d.get("message", {}).get("content")
            if isinstance(content, str) and key in "".join(content.split()):
                hit = n
    return hit
