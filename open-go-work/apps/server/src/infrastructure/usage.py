"""CC jsonl 转录扫描:提取 token 用量记录(数据源唯一真相,含降级直连)。

目录布局:~/.claude/projects/<cwd 路径转义>/<sessionId>.jsonl;只认
`-work-pN` 结尾的项目目录(我们管理的工作区),其余项目不误扫。
同 message.id 多行(CC 流式每块一行)只计末行,免重复累计。
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

from domain.usage import UsageRecord

_WORK_P = re.compile(r"-work-p\d+$")

# TTL 缓存(P0 修复):全量扫是 823ms 级重活,曾在事件循环上冻出全服停摆。
# jsonl 为原地追加(不触发目录 mtime),故用时间窗而非 mtime 键——用量
# 视图容忍分钟级滞后。调用方须在 to_thread 里跑首次扫描。
_cache: dict[str, tuple[float, list[UsageRecord]]] = {}
_TTL = 60.0


def scan_usage(projects_root: Path, *, ttl_sec: float = _TTL) -> list[UsageRecord]:
    root = Path(projects_root)
    key = str(root)
    now = time.monotonic()
    hit = _cache.get(key)
    if hit and now - hit[0] < ttl_sec:
        return list(hit[1])  # 副本:防调用方原地改脏缓存
    records = _scan_all(root)
    _cache[key] = (now, records)
    return list(records)


def _scan_all(root: Path) -> list[UsageRecord]:
    if not root.is_dir():
        return []
    out: list[UsageRecord] = []
    for proj_dir in root.iterdir():
        if not proj_dir.is_dir() or not _WORK_P.search(proj_dir.name):
            continue
        project_key = proj_dir.name.rsplit("-work-", 1)[-1]  # pN
        for jf in proj_dir.glob("*.jsonl"):
            out.extend(_scan_file(jf, project_key))
    return out


def _scan_file(path: Path, project_key: str) -> list[UsageRecord]:
    """单会话文件:同 message.id 取末行(ts 顺序即文件行序)。"""
    session_id = path.stem
    latest: dict[str, UsageRecord] = {}
    try:
        with path.open(encoding="utf-8") as f:
            for line in f:
                try:
                    d = json.loads(line)
                except json.JSONDecodeError:
                    continue  # 残行容忍
                if d.get("type") != "assistant":
                    continue
                msg = d.get("message", {})
                usage = msg.get("usage")
                mid = msg.get("id")
                model = str(msg.get("model", ""))
                if not usage or not mid or model.startswith("<"):
                    continue  # 合成行(<synthetic>)非真实计费,不计
                latest[mid] = UsageRecord(
                    session_id=session_id,
                    project_key=project_key,
                    model=model,
                    ts=str(d.get("timestamp", "")),
                    req_id=str(mid),
                    input_tokens=int(usage.get("input_tokens", 0)),
                    output_tokens=int(usage.get("output_tokens", 0)),
                    cache_read=int(usage.get("cache_read_input_tokens", 0)),
                    cache_creation=int(
                        usage.get("cache_creation_input_tokens", 0)),
                )
    except OSError:
        return []
    return list(latest.values())
