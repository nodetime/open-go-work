"""转录增量索引(2026-12-09 核心改造)用例。

背景:用量扫描每 60 秒把 ~/.claude/projects 下全部转录(实测 63 文件 268MB)逐行
json.loads 一遍,冷扫描 2694ms。抽样显示 88% 的字节是用量不需要的行类型。

底座三件事,各自的正确性在这里钉死:
  1. 增量读取——按字节偏移续读,不重读旧内容
  2. 截断检测——文件变小/mtime 回退 = 被截断或轮转,全量重读
  3. 预筛——解析前先做廉价子串判断跳过无关行;结果必须与全量解析逐项相等
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

from infrastructure.transcript_index import (
    PREFILTER_WINDOW,
    IncrementalReader,
    UsageIndex,
    _prefilter,
)

# ---------------------------------------------------------------- 造转录

def assistant(mid: str, *, inp: int = 10, out: int = 5, model: str = "glm-5.4",
              ts: str = "2026-12-09T00:00:00Z") -> str:
    return json.dumps({"type": "assistant", "timestamp": ts, "message": {
        "id": mid, "model": model, "role": "assistant",
        "content": [{"type": "text", "text": "ok"}],
        "usage": {"input_tokens": inp, "output_tokens": out,
                  "cache_read_input_tokens": 100, "cache_creation_input_tokens": 7},
    }})


def user_line(text: str = "hi") -> str:
    return json.dumps({"type": "user", "message": {"role": "user", "content": text}})


def tool_result(size: int = 2000) -> str:
    """线上体积大头:user 行里塞着大段工具结果(抽样占 40% 字节)。"""
    return json.dumps({"type": "user", "message": {"role": "user", "content": [
        {"type": "tool_result", "content": "x" * size}]}})


def write(p: Path, lines: list[str]) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")


def append(p: Path, lines: list[str]) -> None:
    with p.open("a", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def force_mtime_change(p: Path, delta: float) -> None:
    """文件系统 mtime 精度可能粗于两次写入的间隔,显式拨动以保证测试确定。"""
    st = p.stat()
    os.utime(p, (st.st_atime, st.st_mtime + delta))


# ---------------------------------------------------------------- 预筛

def test_预筛_只放行目标类型_不解析正文():
    assert _prefilter(assistant("a"), ("assistant",)) is True
    assert _prefilter(user_line(), ("assistant",)) is False
    assert _prefilter(tool_result(), ("assistant",)) is False


def test_预筛_类型键前有空格的写法也认():
    # json.dumps 默认无空格,但转录是别的程序写的,不保证。两种写法都要认。
    assert _prefilter('{"type": "assistant", "message": {}}', ("assistant",)) is True
    assert _prefilter('{"parentUuid":null,"type":"assistant"}', ("assistant",)) is True


def test_预筛_空行与残行不炸():
    for bad in ("", "   ", "{", "not json at all", "[" * 300):
        assert _prefilter(bad, ("assistant",)) is False


def test_预筛_只看行首窗口_不受超长行拖累():
    """预筛的意义就在这里:体积大头的行不该被完整扫描。"""
    big = tool_result(500_000)
    t0 = time.perf_counter()
    for _ in range(200):
        assert _prefilter(big, ("assistant",)) is False
    per_call_us = (time.perf_counter() - t0) / 200 * 1_000_000
    # 只切行首 64 字节:每次应在个位数微秒;全行扫描 500KB 要几百微秒
    assert per_call_us < 50, f"预筛单次耗时 {per_call_us:.0f}µs,疑似扫描了整行"


def test_预筛_目标类型不在行首窗口内时如实返回False_由调用方兜底():
    """诚实标注这条启发式的边界:type 不在前 64 字节就会漏。

    调用方(IncrementalReader)因此只在「type 确实靠前」的转录上用预筛;见下一个用例。"""
    padded = '{"' + "k" * 300 + '":1,"type":"assistant"}'   # type 在第 308 字节,超出 256
    assert _prefilter(padded, ("assistant",)) is False


def test_预筛_对线上真实格式的行不漏不误(tmp_path: Path):
    """用**线上真实形状**的行验证:预筛结果 == 全量解析结果。

    关键在字段顺序。2026-12-09 实测线上一轮转录的形状:
      assistant  顶层 type 排在整个 message **之后**(中位数第 1248 字节,最远 37 万),
                 而 message 的第一个键是 "id"
      user       message 的第一个键是 "role"
      attachment 第三个键是 "attachment"
      其他       type 就在最前面
    初版这条测试用的行把 type 写在最前面(想当然的格式),全绿但验的不是线上格式——
    真实数据上旧规则 78% 的文件失准。所以这里的行必须照线上形状造。"""
    # 用函数拼行首而不是 str.format:JSON 里的花括号会被 format 当占位符
    def head(parent: str) -> str:
        return '"parentUuid":"' + parent + '","isSidechain":false,'

    lines = [
        # assistant:message 里有大段思考与工具调用,type 被挤到几千字节之后
        head("u1") + '"message":{"id":"msg_1","type":"message","role":"assistant",'
        '"model":"glm-5.3","content":[{"type":"thinking","thinking":"' + "t" * 1500
        + '"},{"type":"tool_use","id":"call_1","name":"Bash","input":{"command":"ls"}}],'
        '"usage":{"input_tokens":3,"output_tokens":4}},"type":"assistant","uuid":"a1"',
        # assistant 的流式分片:type 在前
        head("a1") + '"type":"assistant","uuid":"a2","message":{"id":"msg_2",'
        '"role":"assistant","model":"glm-5.3","usage":{"input_tokens":5,"output_tokens":6}}',
        # user:message 第一个键是 role(不是 id)——不能被 assistant 的形状规则放行
        head("a2") + '"message":{"role":"user","content":[{"tool_use_id":"call_1",'
        '"type":"tool_result","content":"' + "y" * 3000 + '"}]},"type":"user","uuid":"u2"',
        # 诊断行:message 第一个键是 diagnostics;靠 type 在前这一条被放行
        head("a2") + '"type":"assistant","uuid":"a3","message":{"diagnostics":{},'
        '"id":"msg_3","container":null}',
        '{"type":"attachment","attachment":{"type":"todo","todos":[]}}',
        '{"type":"system","subtype":"turn_duration","durationMs":12}',
    ]
    # head() 只给行首的键,最外层的花括号这里统一补上
    lines = [ln if ln.startswith("{") else "{" + ln + "}" for ln in lines]
    for ln in lines:
        json.loads(ln)  # 造的数据必须是合法 JSON,否则验的是坏数据
    # 数据得真的具备「type 在窗口外」的特征,否则这条测试验不出按形状判断的价值
    assert lines[0].index('"type":"assistant"') > PREFILTER_WINDOW
    assert lines[0].index('"message":{"id":"') < PREFILTER_WINDOW

    def _true_type(ln: str) -> object:
        return json.loads(ln).get("type")

    keep = [ln for ln in lines if _prefilter(ln, ("assistant",))]
    truth = [ln for ln in lines if _true_type(ln) == "assistant"]
    assert keep == truth
    # 逐条钉死:哪些必须放行(防止「两边都错、恰好相等」骗过上面)
    assert [_true_type(ln) for ln in keep] == ["assistant", "assistant", "assistant"]
    assert "y" * 3000 not in "".join(keep)


# ---------------------------------------------------------------- 增量读取

def test_增量_首次全读_之后只读新增(tmp_path: Path):
    p = tmp_path / "a-work-p1" / "s1.jsonl"
    write(p, [user_line(), assistant("m1"), assistant("m2")])
    r = IncrementalReader(types=("assistant",))

    res = r.read_new(p)
    assert res is not None and res.full is True
    assert [x["req_id"] for x in res.records] == ["m1", "m2"]
    assert res.progress.offset == p.stat().st_size  # 读完了

    append(p, [user_line(), assistant("m3")])
    force_mtime_change(p, 2)
    res2 = r.read_new(p, since=res.progress)
    assert res2 is not None and res2.full is False
    assert [x["req_id"] for x in res2.records] == ["m3"]  # 只有新增的
    assert res2.progress.offset == p.stat().st_size


def test_增量_没有新增时返回空_且不推进偏移(tmp_path: Path):
    p = tmp_path / "a-work-p1" / "s1.jsonl"
    write(p, [assistant("m1")])
    r = IncrementalReader(types=("assistant",))
    res = r.read_new(p)
    res2 = r.read_new(p, since=res.progress)
    assert res2 is not None
    assert res2.records == []
    assert res2.progress.offset == res.progress.offset


def test_增量_统计只解析新增行数_不碰旧内容(tmp_path: Path):
    """100 倍的来源:用计数器证明旧字节不再被解析。"""
    p = tmp_path / "a-work-p1" / "s1.jsonl"
    write(p, [tool_result(4000) for _ in range(300)] + [assistant("m1")])
    r = IncrementalReader(types=("assistant",))
    res = r.read_new(p)
    # 首次:全量解析(要校验预筛),301 行都过一遍——这是付一次的钱
    assert r.parsed_lines == 301
    first_parsed = r.parsed_lines
    assert str(p) in r.trusted  # 校验通过,此后的增量才信任预筛

    append(p, [tool_result(), assistant("m2")])
    force_mtime_change(p, 2)
    r.read_new(p, since=res.progress)
    # 第二次:新增 2 行里只解析了 1 行 assistant;旧有的 301 行一行没碰
    assert r.parsed_lines - first_parsed == 1


def test_截断_文件变小则全量重读(tmp_path: Path):
    """rewind 的 truncate_before_nth_user 会真的截断转录文件。"""
    p = tmp_path / "a-work-p1" / "s1.jsonl"
    write(p, [user_line(), assistant("m1"), assistant("m2"), assistant("m3")])
    r = IncrementalReader(types=("assistant",))
    res = r.read_new(p)
    assert res is not None and res.progress.offset == p.stat().st_size

    # 截断:只留前两行
    write(p, [user_line(), assistant("m1")])
    force_mtime_change(p, -10)  # mtime 回退也要能触发
    res2 = r.read_new(p, since=res.progress)
    assert res2 is not None and res2.full is True  # 如实报告:这次是从头读
    assert [x["req_id"] for x in res2.records] == ["m1"]  # 从头重读后的全部
    assert res2.progress.offset == p.stat().st_size


def test_截断_文件被删除则进度清掉(tmp_path: Path):
    p = tmp_path / "a-work-p1" / "gone.jsonl"
    write(p, [assistant("m1")])
    r = IncrementalReader(types=("assistant",))
    res = r.read_new(p)
    p.unlink()
    assert r.read_new(p, since=res.progress) is None  # 文件没了:如实返回 None

    idx = UsageIndex(tmp_path / "idx.db")
    idx.sync(tmp_path)
    assert idx.progress_of(p) is None


def test_读取器_同一message_id多行如实返回_去重留给入库(tmp_path: Path):
    """流式分片:同一 id 先出一行部分用量,终值在后面的行。

    读取器是底层,如实返回每一行;「同 id 取末行」是入库时 INSERT OR REPLACE 做到
    的(见 test_索引_同id终值覆盖旧值)。分层清楚,读取器才知道自己到底读了什么。"""
    p = tmp_path / "a-work-p1" / "s1.jsonl"
    write(p, [assistant("m1", inp=3, out=1), tool_result(), assistant("m1", inp=3, out=42)])
    res = IncrementalReader(types=("assistant",)).read_new(p)
    assert res is not None
    assert [x["output_tokens"] for x in res.records] == [1, 42]


def test_过滤_合成行与无用量行不计(tmp_path: Path):
    p = tmp_path / "a-work-p1" / "s1.jsonl"
    write(p, [
        assistant("real"),
        json.dumps({"type": "assistant", "message": {"id": "syn", "model": "<synthetic>",
                                                       "usage": {"input_tokens": 1}}}),
        json.dumps({"type": "assistant", "message": {"id": "nouse", "model": "m"}}),  # 无 usage
    ])
    res = IncrementalReader(types=("assistant",)).read_new(p)
    assert res is not None and [x["req_id"] for x in res.records] == ["real"]


def test_残行容忍_半行与坏行跳过不炸(tmp_path: Path):
    """转录正在被写时,最后一行可能只有一半。"""
    p = tmp_path / "a-work-p1" / "s1.jsonl"
    write(p, [assistant("m1")])
    with p.open("a", encoding="utf-8") as f:
        f.write('{"type":"assistant","message":{"id":"half"')  # 没换行的半行
    res = IncrementalReader(types=("assistant",)).read_new(p)
    assert res is not None and [x["req_id"] for x in res.records] == ["m1"]
    # 半行没被当成完整行消费:偏移停在它之前,补全后会读到
    assert res.progress.offset < p.stat().st_size
    with p.open("a", encoding="utf-8") as f:
        f.write(',"usage":{"input_tokens":1,"output_tokens":1}}}\n')
    force_mtime_change(p, 2)
    r = IncrementalReader(types=("assistant",))
    res2 = r.read_new(p, since=res.progress)
    assert res2 is not None and [x["req_id"] for x in res2.records] == ["half"]


# ---------------------------------------------------------------- 索引库

def test_索引_首次同步后可按项目与会话查(tmp_path: Path):
    d1 = tmp_path / "x-work-p1"
    d2 = tmp_path / "y-work-p2"
    write(d1 / "s1.jsonl", [assistant("a"), assistant("b")])
    write(d2 / "s2.jsonl", [assistant("c")])
    idx = UsageIndex(tmp_path / "idx.db")
    idx.sync(tmp_path)
    recs = idx.usage_records()
    assert sorted(r["req_id"] for r in recs) == ["a", "b", "c"]
    assert {r["project_key"] for r in recs} == {"p1", "p2"}
    assert {r["session_id"] for r in recs} == {"s1", "s2"}


def test_索引_非工作目录不扫(tmp_path: Path):
    write(tmp_path / "unrelated" / "s.jsonl", [assistant("nope")])
    write(tmp_path / "ok-work-p3" / "s.jsonl", [assistant("yep")])
    idx = UsageIndex(tmp_path / "idx.db")
    idx.sync(tmp_path)
    assert [r["req_id"] for r in idx.usage_records()] == ["yep"]


def test_索引_增量同步后新记录入库_旧记录不丢(tmp_path: Path):
    d = tmp_path / "x-work-p1"
    p = d / "s1.jsonl"
    write(p, [assistant("a")])
    idx = UsageIndex(tmp_path / "idx.db")
    idx.sync(tmp_path)
    append(p, [assistant("b")])
    force_mtime_change(p, 2)
    idx.sync(tmp_path)
    assert sorted(r["req_id"] for r in idx.usage_records()) == ["a", "b"]


def test_索引_同步两次第二次不重读(tmp_path: Path):
    p = tmp_path / "x-work-p1" / "s1.jsonl"
    write(p, [tool_result(3000) for _ in range(200)] + [assistant("a")])
    idx = UsageIndex(tmp_path / "idx.db")
    idx.sync(tmp_path)
    n1 = idx.reader.parsed_lines
    assert n1 == 201  # 首次全量(校验预筛):200 行工具结果 + 1 行 assistant
    idx.sync(tmp_path)
    assert idx.reader.parsed_lines == n1  # 第二次一行都没解析:没有新增内容


def test_索引_文件截断后以文件为准_索引里旧记录被清掉(tmp_path: Path):
    """回退截断转录后,索引不能还留着被截掉的那部分用量。"""
    p = tmp_path / "x-work-p1" / "s1.jsonl"
    write(p, [assistant("a"), assistant("b"), assistant("c")])
    idx = UsageIndex(tmp_path / "idx.db")
    idx.sync(tmp_path)
    assert len(idx.usage_records()) == 3

    write(p, [assistant("a")])          # 截断只剩 1 条
    force_mtime_change(p, -10)
    idx.sync(tmp_path)
    assert [r["req_id"] for r in idx.usage_records()] == ["a"]


def test_索引_同id终值覆盖旧值(tmp_path: Path):
    p = tmp_path / "x-work-p1" / "s1.jsonl"
    write(p, [assistant("m", out=1)])
    idx = UsageIndex(tmp_path / "idx.db")
    idx.sync(tmp_path)
    append(p, [assistant("m", out=99)])
    force_mtime_change(p, 2)
    idx.sync(tmp_path)
    recs = [r for r in idx.usage_records() if r["req_id"] == "m"]
    assert len(recs) == 1 and recs[0]["output_tokens"] == 99


def test_索引_库文件可删后重建_结果一致(tmp_path: Path):
    """派生数据:删库重建是它的恢复手段,必须真的能用。"""
    d = tmp_path / "x-work-p1"
    write(d / "s1.jsonl", [assistant("a"), tool_result(), assistant("b", out=7)])
    db = tmp_path / "idx.db"
    def _dump(ix: UsageIndex) -> list[tuple[str, int]]:
        ix.sync(tmp_path)
        return sorted((r["req_id"], r["output_tokens"]) for r in ix.usage_records())

    a = UsageIndex(db)
    before = _dump(a)
    db.unlink()
    b = UsageIndex(db)
    after = _dump(b)
    assert before == after == [("a", 5), ("b", 7)]


def test_索引_用量数字与旧的全量扫描逐项相等(tmp_path: Path):
    """等价性闸门:新底座算出来的必须和被替换掉的旧实现一模一样。"""
    from infrastructure.usage import _scan_all

    d = tmp_path / "eq-work-p1"
    p = d / "s1.jsonl"
    write(p, [
        user_line(), assistant("m1", inp=11, out=1), tool_result(),
        assistant("m2", model="<synthetic>"),            # 旧实现不计
        assistant("m3"), assistant("m3", out=3),          # 同 id 取末行
        # user 行即使带 usage 也不计:只认 assistant 行
        json.dumps({"type": "user", "message": {"id": "u", "usage": {"input_tokens": 9}}}),
    ])
    write(d / "s2.jsonl", [assistant("m9", out=8)])
    write(tmp_path / "skip-me" / "s3.jsonl", [assistant("nope")])  # 非工作目录

    old = sorted((r.req_id, r.project_key, r.session_id, r.model, r.input_tokens,
                  r.output_tokens, r.cache_read, r.cache_creation) for r in _scan_all(tmp_path))
    idx = UsageIndex(tmp_path / "idx.db")
    idx.sync(tmp_path)
    new = sorted(
        (
            r["req_id"],
            r["project_key"],
            r["session_id"],
            r["model"],
            r["input_tokens"],
            r["output_tokens"],
            r["cache_read"],
            r["cache_creation"],
        )
        for r in idx.usage_records()
    )
    assert new == old
    assert [x[0] for x in old] == ["m1", "m3", "m9"]


# ---------------------------------------------------------------- 预筛的保险

def _late_type_line(mid: str) -> str:
    """type 被前面的大字段挤到窗口之外的 assistant 行。

    线上实锤(2026-12-09 抽样 3000 行):attachment 行的 type 最远在 13.6KB 处,
    34% 的行 type 超出 256 字节窗口。目标类型若也这样写,预筛会静默漏掉它。"""
    return ('{"parentUuid":null,"isSidechain":false,"blob":"' + "z" * 400
            + '","type":"assistant","message":{"id":"' + mid
            + '","model":"m","usage":{"input_tokens":1,"output_tokens":2}}}')


def test_保险_目标行的type在窗口外时_不会被漏掉(tmp_path: Path):
    """这是预筛最危险的失败方式:不报错,只是悄悄少算。"""
    p = tmp_path / "x-work-p1" / "s1.jsonl"
    write(p, [assistant("early"), _late_type_line("late")])
    idx = UsageIndex(tmp_path / "idx.db")
    idx.sync(tmp_path)
    assert sorted(r["req_id"] for r in idx.usage_records()) == ["early", "late"]
    # 校验发现预筛对这份文件失准 → 不再信任
    assert str(p) in idx.reader.mistrust and str(p) not in idx.reader.trusted


def test_保险_失准的文件_之后新增内容走全量解析_照样不漏(tmp_path: Path):
    p = tmp_path / "x-work-p1" / "s1.jsonl"
    write(p, [_late_type_line("late1")])
    idx = UsageIndex(tmp_path / "idx.db")
    idx.sync(tmp_path)
    append(p, [_late_type_line("late2"), assistant("early2")])
    force_mtime_change(p, 2)
    idx.sync(tmp_path)
    assert sorted(r["req_id"] for r in idx.usage_records()) == ["early2", "late1", "late2"]


def test_保险_校验通过的文件_增量时才启用预筛_省解析(tmp_path: Path):
    """预筛的收益只在校验通过之后兑现——而且要能证明它真的省了。"""
    p = tmp_path / "x-work-p1" / "s1.jsonl"
    write(p, [tool_result(3000) for _ in range(100)] + [assistant("a")])
    idx = UsageIndex(tmp_path / "idx.db")
    idx.sync(tmp_path)
    key = str(p)
    assert key in idx.reader.trusted and key not in idx.reader.mistrust
    before = idx.reader.parsed_lines
    append(p, [tool_result(3000) for _ in range(100)] + [assistant("b")])
    force_mtime_change(p, 2)
    idx.sync(tmp_path)
    # 增量 101 行里只解析了 1 行:预筛生效
    assert idx.reader.parsed_lines - before == 1
    assert [r["req_id"] for r in idx.usage_records() if r["req_id"] == "b"]


def test_保险_首次全量解析_预筛的收益从增量开始(tmp_path: Path):
    """如实记录代价:首次读取全量解析(要校验预筛),省的是之后的每一次增量。

    parsed_lines 只量「为产出记录而做的解析」;校验那一遍不计入——这个指标的
    用途是证明增量路径没做无用功,把校验混进去会让它失去意义。"""
    p = tmp_path / "x-work-p1" / "s1.jsonl"
    write(p, [tool_result() for _ in range(50)] + [assistant("a")])
    idx = UsageIndex(tmp_path / "idx.db")
    idx.sync(tmp_path)
    assert idx.reader.parsed_lines == 51          # 首次:全量,没启用预筛
    assert str(p) in idx.reader.trusted            # 校验通过
    append(p, [tool_result() for _ in range(50)] + [assistant("b")])
    force_mtime_change(p, 2)
    idx.sync(tmp_path)
    assert idx.reader.parsed_lines == 52          # 增量 51 行只解析了 1 行


# ---------------------------------------------------------------- _num:与旧实现的容错逐项一致

@pytest.mark.parametrize(
    "v",
    [None, 0, 5, -3, 1.9, -0.5, "7", "", "abc", True, False, [1], {"a": 1}, 2**53],
)
def test_num_与旧实现的容错逐项一致(v):
    """旧实现写的是 int(x or 0);新实现显式分派。任何输入两者必须相等。"""
    from infrastructure.transcript_index import _num

    try:
        old = int(v or 0)
    except (TypeError, ValueError):
        old = 0
    assert _num(v) == old


def test_should_keep_records_of_every_root_when_syncing_several_roots(tmp_path: Path) -> None:
    """本机转录与远端副本是两个根:一次同步必须同时覆盖,任何一边都不能被当成「已删除」清掉。"""
    local = tmp_path / "local"
    mirror = tmp_path / "mirror"
    write(local / "-srv-data-work-p1" / "a.jsonl", [assistant("m-local")])
    write(mirror / "node3-work-p7" / "b.jsonl", [assistant("m-remote")])
    index = UsageIndex(tmp_path / "idx.db")
    index.sync([local, mirror])
    index.sync([local, mirror])
    by_project = {r["project_key"]: r["req_id"] for r in index.usage_records()}
    assert by_project == {"p1": "m-local", "p7": "m-remote"}


def test_should_accept_a_single_root_when_syncing(tmp_path: Path) -> None:
    write(tmp_path / "-srv-work-p2" / "c.jsonl", [assistant("m-one")])
    index = UsageIndex(tmp_path / "idx.db")
    index.sync(tmp_path)
    assert [r["req_id"] for r in index.usage_records()] == ["m-one"]
