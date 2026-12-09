"""CC jsonl 转录扫描:提取 token 用量记录(数据源唯一真相,含降级直连)。

目录布局:~/.claude/projects/<cwd 路径转义>/<sessionId>.jsonl;只认
`-work-pN` 结尾的项目目录(我们管理的工作区),其余项目不误扫。
同 message.id 多行(CC 流式每块一行)只计末行,免重复累计。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from domain.usage import UsageRecord
from infrastructure.transcript_index import UsageIndex

_WORK_P = re.compile(r"-work-p\d+$")

# 2026-12-09 核心改造:全量扫描 → 增量索引。
#
# 旧实现每 60 秒把全部转录(实测 63 文件 268MB)逐行 json.loads 一遍,冷扫描
# 2.7 秒、缓存过期后首个请求 2.9 秒。现在解析结果进独立索引库
# (transcript_index.UsageIndex):每次只同步新增的字节(实测稳态 9ms),再从库里读。
# 签名与返回类型不变,调用方(routes 的三处 to_thread)无需改动。
#
# 索引库实例由组装根(main.py)创建并传入——本模块不自己读配置、不持有全局状态,
# 测试里传临时目录的库,不会碰到生产数据。索引库是派生数据:删掉 db 文件即重建。


def open_usage_index(db_path: Path) -> UsageIndex:
    """创建/打开用量索引库。组装根调用一次,把结果传给 scan_usage。"""
    return UsageIndex(Path(db_path))


def scan_usage(projects_root: Path, index: UsageIndex) -> list[UsageRecord]:
    """全部用量记录(每条 message.id 一行,已去重)。

    必须在 to_thread 里调用(现状如此):首次调用要全量建索引(秒级),
    之后每次只同步新增内容(毫秒级)。projects_root 不是目录 → 空列表。
    """
    root = Path(projects_root)
    if not root.is_dir():
        return []
    index.sync(root)
    return [
        UsageRecord(
            session_id=r["session_id"], project_key=r["project_key"], model=r["model"],
            ts=r["ts"], req_id=r["req_id"], input_tokens=r["input_tokens"],
            output_tokens=r["output_tokens"], cache_read=r["cache_read"],
            cache_creation=r["cache_creation"],
        )
        for r in index.usage_records()
    ]


# ---- 旧的全量扫描(参照实现,不再是生产路径) -------------------------------
# 2026-12-09 核心改造后生产走上面的增量索引。这两段保留的唯一用途是当**等价性
# 闸门的对照基准**:test_transcript_index 用它在同一批转录上算一遍,要求新底座
# 逐条相等。改这里的解析口径 = 改「用量怎么算」的基准,要和新实现一起改。
# 不要删:删了就没人证明新实现和改造前算得一样。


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
    """【参照实现】单会话文件全量扫描:同 message.id 取末行(ts 顺序即文件行序)。"""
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
