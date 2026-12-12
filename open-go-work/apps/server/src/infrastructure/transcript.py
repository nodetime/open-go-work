"""CC 转录定位与截断:rewind 的文件面(纯函数,不碰池/DB)。

2026-12-09 核心改造:流式逐行读 + 行首预筛,取代 `read_text().splitlines()`。

旧实现在最大的会话(146MB)上实测:三个函数各读一遍,一次回退卡 6.7 秒、
峰值内存 1.48GB——read_text 把整个文件读成一个字符串再切成几十万个行对象,
是文件体积的十倍;而且每一行都完整 json.loads,但真人类行只占极小一部分。
四个函数的签名与返回值不变,rewind_service 无需改动。

预筛依据是行首窗口内的两个片段(不假设键的顺序,对空白宽容;实测最大的会话
40389 行里跳过 88%、310 条真人类行全部命中):
    "role":"user","content":"…"   真人类行:role 是 user 且 content 是**字符串**
    "type":"user"                 兜底:带包装/其他写法的 user 行,一律放行去解析
其他行(tool_result、assistant、attachment…)行首没有这两个片段,直接跳过不解析。
预筛是「宁可多解析、不可漏」的:两条规则取并集——漏报才是错(会数错轮数、
截错位置),误放行只是多解析一行。判对与否始终以解析后的 _is_human 为准。
"""
import json
import re
import shutil
import time
from pathlib import Path

# 真人类行:role 是 user 且紧跟字符串 content(tool_result 的 content 是数组,不匹配)
_HUMAN_SIG = re.compile(r'"role"\s*:\s*"user"\s*,\s*"content"\s*:\s*"')
# 兜底:顶层 type 是 user(测试数据与带包装的行)
_TYPE_USER_SIG = re.compile(r'"type"\s*:\s*"user"')
_PREFILTER_WINDOW = 256
_BACKUPS_KEPT = 3
_NS_PER_MS = 1_000_000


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


def _may_be_user(line: str) -> bool:
    """这一行有没有可能是 user 行(解析前的廉价判断,只看行首 _PREFILTER_WINDOW 字节)。"""
    head = line[:_PREFILTER_WINDOW]
    return bool(_HUMAN_SIG.search(head) or _TYPE_USER_SIG.search(head))


def _human_lines(p: Path):
    """逐行产出真人类 user 行 (序号从 1 起, 解析后的 dict)。流式读,内存 O(最长行)。

    只对行首像 user 行的做 json.loads;解析后仍以 _is_human 为准(预筛只负责省,
    不负责判对)。坏行(转录正在写时的半行等)跳过。
    """
    n = 0
    with p.open(encoding="utf-8") as f:
        for line in f:
            if not line.strip() or not _may_be_user(line):
                continue
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            if _is_human(d):
                n += 1
                yield n, d


def count_user_turns(p: Path) -> int:
    return sum(1 for _ in _human_lines(p))


def nth_user_text(p: Path, n: int) -> str:
    """第 n 个真人类 user 行的原文(message.content);越界/缺失返回 ""。

    rewind 的文本锚定面:截断前校验「事件轮号指向的行」确实是那条消息,
    防失败轮(prompt 已落账、转录未写行)造成的轮号-转录错位静默截错。
    """
    for i, d in _human_lines(p):
        if i == n:
            return d["message"]["content"]
    return ""


def truncate_before_nth_user(p: Path, n: int) -> int:
    """原样截断到第 n 个人类 user 行之前,返回保留行数。

    语义:保留第 n 个真人类 user 行之前的全部行(tool_use/tool_result/
    侧链等一律原样保留,不过滤),与 CC 官方 rewind/fork 的截文件方式一致,
    保证 --resume 时 assistant 的 tool_use 与 tool_result 配对完整。
    先整文件备份为 .rewind-<ts>.bak,同前缀 bak 只留最新 3 份。

    保留的行**原样字节**写回(不重新序列化),与旧行为一致;备份直接复制原文件,
    不经过内存里的字符串。截断点靠「流式数真人类行」定位,同样不整文件进内存。

    末尾换行:旧实现写的是 "\\n".join(keep) + "\\n",所以**即使一行都不保留也会留下
    一个换行**(截到第一条之前 → 文件内容是 b"\\n" 而不是空)。这个行为保持不变——
    它是线上跑了很久的事实,CC 的 --resume 对「空文件」和「只有一个换行」是否同等
    对待没有验证过,改造不该顺手改变它。(实测 113/113 个转录都以换行结尾。)
    """
    _backup(p)

    tmp = p.with_name(f"{p.stem}.rewind-{int(time.time())}.tmp")
    seen, keep = 0, 0
    done = False
    with p.open("rb") as src, tmp.open("wb") as dst:
        for raw in src:
            line = raw.decode("utf-8", "replace")
            if not done and line.strip() and _may_be_user(line):
                try:
                    d = json.loads(line)
                except json.JSONDecodeError:
                    d = {}
                if _is_human(d):
                    seen += 1
                    if seen == n:
                        done = True   # 从这一行起全部丢弃;本行不写
                        continue
            if done:
                continue
            dst.write(raw)
            keep += 1
        if keep == 0:
            dst.write(b"\n")   # 与旧实现一致:清空时留一个换行,不是 0 字节
    tmp.replace(p)
    return keep


def cut_offset_before_nth_user(p: Path, n: int) -> int:
    """第 n 个真人类 user 行的起始字节偏移,即 truncate_before_nth_user 保留的字节数。

    远端回退用:转录在归属机器上,控制面在本地副本上算出偏移,截断由节点执行。
    判定与 truncate_before_nth_user 同一套(预筛 + _is_human);第 n 行不存在返回文件大小
    (全部保留)。偏移为 0 时节点同样留一个换行,与本地截空的结果一致。
    """
    seen, offset = 0, 0
    with p.open("rb") as src:
        for raw in src:
            line = raw.decode("utf-8", "replace")
            if line.strip() and _may_be_user(line):
                try:
                    d = json.loads(line)
                except json.JSONDecodeError:
                    d = {}
                if _is_human(d):
                    seen += 1
                    if seen == n:
                        return offset
            offset += len(raw)
    return offset


def _backup(p: Path) -> None:
    """整文件备份为 <stem>.rewind-<毫秒>.bak,只留最新 _BACKUPS_KEPT 份。

    独占创建:同一秒(甚至同一毫秒)两次回退也各留原件,不会互相覆盖。
    按时间戳数值排序淘汰:旧版按秒命名(10 位)的备份自然排在毫秒(13 位)之前。
    """
    stamp = time.time_ns() // _NS_PER_MS
    while True:
        bak = p.with_name(f"{p.stem}.rewind-{stamp}.bak")
        try:
            with p.open("rb") as src, bak.open("xb") as dst:
                shutil.copyfileobj(src, dst)
            break
        except FileExistsError:
            stamp += 1
    olds = sorted(p.parent.glob(f"{p.stem}.rewind-*.bak"), key=_backup_stamp)
    for b in olds[:-_BACKUPS_KEPT]:
        b.unlink(missing_ok=True)


def _backup_stamp(bak: Path) -> int:
    stamp = bak.name.rsplit(".rewind-", 1)[-1].removesuffix(".bak")
    return int(stamp) if stamp.isdigit() else 0


def find_user_by_text(p: Path, anchor: str) -> int:
    """按文本定位真人类行序号(1 起);找不到 0;同文多条取最后一个。

    anchor 去空白取前 24 字做子串匹配(与回滚锚定同口径)——
    转录行可能带包装,子串方向:anchor 片段 in 行原文。
    """
    key = "".join(anchor.split())[:24]
    if not key:
        return 0
    hit = 0
    for i, d in _human_lines(p):
        content = d.get("message", {}).get("content")
        if isinstance(content, str) and key in "".join(content.split()):
            hit = i
    return hit
