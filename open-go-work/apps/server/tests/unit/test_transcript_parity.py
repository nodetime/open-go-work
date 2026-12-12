"""transcript.py 新旧实现等价性(2026-12-09 核心改造)。

改造把 rewind 用的四个文件函数从 `read_text().splitlines()`(整文件进内存,最大的
会话 146MB → 峰值 1.48GB、一次回退卡 6.7 秒)换成流式逐行 + 行首预筛。
签名与返回值不变;这个文件用**改造前的实现**当基准,逐项比对。

基准实现从 git 历史里取(HEAD~ 里提交 8f8b0f4 时的版本),原样 exec 进一个独立
命名空间——不复制粘贴,避免基准本身跟着新实现一起漂移。
"""
from __future__ import annotations

import json
import subprocess
import types
from pathlib import Path

import pytest

import infrastructure.transcript as new

REPO = Path(__file__).resolve().parents[5]
BASELINE_COMMIT = "8f8b0f4"
_BASELINE_SRC = subprocess.run(
    ["git", "-C", str(REPO), "show", f"{BASELINE_COMMIT}:open-go-work/apps/server/src/"
     f"infrastructure/transcript.py"],
    capture_output=True, text=True, check=True,
).stdout
# 基准实现装进一个独立的模块对象(不能挂到类上:类属性调用会把类当 self 传进去)
old = types.ModuleType("transcript_baseline")
exec(compile(_BASELINE_SRC, "<baseline transcript.py>", "exec"), old.__dict__)


def _user(text: str, **extra) -> dict:
    return {"type": "user", "message": {"role": "user", "content": text}, **extra}


def _realistic_user(text: str) -> str:
    """线上真实形状:顶层 type 在整个 message 之后(流式解析出的字典键序)。"""
    return json.dumps({"parentUuid": None, "isSidechain": False,
                       "message": {"role": "user", "content": text},
                       "type": "user", "uuid": "u"})


def _assistant() -> dict:
    return {"type": "assistant", "message": {"id": "m", "role": "assistant",
                                              "content": [{"type": "text", "text": "ok"}]}}


def _tool_result() -> dict:
    """user 行但 content 是数组:不是真人类行。线上体积大头。"""
    return {"type": "user", "message": {"role": "user", "content": [
        {"type": "tool_result", "content": "x" * 5000}]}}


def _write(p: Path, rows: list) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    out = []
    for r in rows:
        out.append(r if isinstance(r, str) else json.dumps(r, ensure_ascii=False))
    p.write_text("\n".join(out) + "\n", encoding="utf-8")


CASES: dict[str, list] = {
    "空文件": [],
    "只有一条": [_user("唯一")],
    "典型混合": [
        _user("第一条"), _assistant(), _tool_result(), _user("第二条  多  空格"),
        {"type": "user", "isSidechain": True, "message": {"content": "侧链"}},
        {"type": "user", "message": {"content": [{"tool_result_id": "x"}]}},
        _user("第三条"), {"type": "attachment", "attachment": {}}, _user("第四条"),
    ],
    "线上真实形状": [
        _realistic_user("帮我看看这个"), json.dumps(_assistant()), json.dumps(_tool_result()),
        _realistic_user("再改一下"), json.dumps(_tool_result()),
        _realistic_user("最后一条"),
    ],
    "同文多条": [_user("重复"), _user("别的"), _user("重复"), _user("重复")],
    "空行与坏行": [
        "", "   ", "{坏行", _user("一"), "", "not json", _user("二"), "{",
    ],
    "中文与emoji": [_user("你好,世界 🌏"), _user("🎉"), _user("   ")],
    "content 是空串": [_user(""), _user("有内容"), _user("")],
}


@pytest.fixture(params=sorted(CASES), ids=sorted(CASES))
def pair(tmp_path: Path, request) -> tuple[Path, Path]:
    """同一份数据写到两个文件:一个给旧实现、一个给新实现。"""
    a = tmp_path / "old-work-p1" / "s.jsonl"
    b = tmp_path / "new-work-p1" / "s.jsonl"
    _write(a, CASES[request.param])
    _write(b, CASES[request.param])
    return a, b


# ---------------------------------------------------------------- 三个只读函数

def test_count_user_turns_新旧相等(pair):
    a, b = pair
    assert new.count_user_turns(b) == old.count_user_turns(a)


@pytest.mark.parametrize("n", [0, 1, 2, 3, 4, 99])
def test_nth_user_text_新旧相等(pair, n):
    a, b = pair
    assert new.nth_user_text(b, n) == old.nth_user_text(a, n)


@pytest.mark.parametrize("anchor", ["第一条", "重复", "  多  空格 ", "不存在的文本", "", "   ",
                                    "你好,世界", "🎉", "最后一条"])
def test_find_user_by_text_新旧相等(pair, anchor):
    a, b = pair
    assert new.find_user_by_text(b, anchor) == old.find_user_by_text(a, anchor)


# ---------------------------------------------------------------- 截断(会改文件)

@pytest.mark.parametrize("n", [1, 2, 3, 4])
def test_truncate_新旧结果逐字节相等(pair, n):
    """截断是会真改转录的危险操作:结果必须和旧实现逐字节一致。"""
    a, b = pair
    total = old.count_user_turns(a)
    if n > total:
        pytest.skip("n 超出该用例的轮数")
    r_old = old.truncate_before_nth_user(a, n)
    r_new = new.truncate_before_nth_user(b, n)
    assert r_old == r_new, "保留行数"
    assert a.read_bytes() == b.read_bytes(), "截断后的文件内容"


def test_truncate_备份是原文件的完整副本(tmp_path):
    p = tmp_path / "x-work-p1" / "s.jsonl"
    _write(p, [_user("一"), _assistant(), _user("二"), _user("三")])
    before = p.read_bytes()
    new.truncate_before_nth_user(p, 3)
    baks = list(p.parent.glob("s.rewind-*.bak"))
    assert len(baks) == 1 and baks[0].read_bytes() == before


def test_truncate_备份最多留三份(tmp_path):
    import time as _t
    p = tmp_path / "x-work-p1" / "s.jsonl"
    _write(p, [_user(str(i)) for i in range(20)])
    for n in [18, 16, 14, 12, 10]:
        # 备份名带秒级时间戳:同一秒内截断会覆盖同名备份,这里拨开时间
        _t.sleep(1.05)
        new.truncate_before_nth_user(p, n)
    assert len(list(p.parent.glob("s.rewind-*.bak"))) == 3


def test_truncate_截断后转录仍是合法的逐行JSON(tmp_path):
    """CC 的 --resume 依赖这个文件:截断不能留下半行。"""
    p = tmp_path / "x-work-p1" / "s.jsonl"
    rows = [_realistic_user(str(i)) if i % 2 == 0 else json.dumps(_tool_result())
            for i in range(40)]
    _write(p, rows)
    keep = new.truncate_before_nth_user(p, 5)
    data = p.read_bytes()
    assert data.endswith(b"\n"), "必须以换行结尾(线上 113/113 个转录如此)"
    lines = data.decode("utf-8").split("\n")[:-1]
    assert len(lines) == keep
    for ln in lines:
        json.loads(ln)   # 每一行都得能解析


def test_truncate_没有临时文件残留(tmp_path):
    p = tmp_path / "x-work-p1" / "s.jsonl"
    _write(p, [_user("一"), _user("二"), _user("三")])
    new.truncate_before_nth_user(p, 2)
    assert list(p.parent.glob("*.tmp")) == []


# ---------------------------------------------------------------- 预筛本身

@pytest.mark.parametrize("line", [
    '{"type": "user", "message": {"content": "空格分隔"}}',
    '{"type":"user","message":{"content":"紧凑"}}',
    '{"parentUuid":null,"isSidechain":false,"message":{"role":"user","content":"线上"},'
    '"type":"user"}',
    '{"zFirst":1,"message":{"role":"user","content":"键顺序变了"},"type":"user"}',
    '{"type":"user","isSidechain":true,"message":{"content":"侧链也放行"}',
])
def test_预筛_对空白与键顺序宽容(line):
    assert new._may_be_user(line) is True


@pytest.mark.parametrize("line", [
    '{"type":"assistant","message":{"id":"m","role":"assistant"}}',
    '{"type":"attachment","attachment":{"type":"todo"}}',
    '{"parentUuid":null,"message":{"role":"user","content":[{"type":"tool_result"}]}',
    '',
    '   ',
    '{坏行',
])
def test_预筛_明显不是user行的直接跳过(line):
    assert new._may_be_user(line) is False


def test_预筛_对线上最大转录_真人类行零漏报():
    """预筛的可靠性只能用真实数据验:合成数据验不出格式差异(改造中踩过)。"""
    root = Path.home() / ".claude" / "projects"
    fs = [p for d in root.iterdir() if d.is_dir() and "-work-p" in d.name
          for p in d.glob("*.jsonl")]
    if not fs:
        pytest.skip("本机没有转录")
    checked = 0
    for p in fs:
        before = p.stat().st_size
        truth = old.count_user_turns(p)
        got = new.count_user_turns(p)
        if p.stat().st_size != before:
            # 比对期间这个文件被写过(生产机上有会话在写):两次读到的不是同一份内容,
            # 差异说明不了新旧实现是否等价,这个文件这次不作数
            continue
        assert got == truth, p.name
        checked += got
    assert checked > 0


# ---------------------------------------------------------------- 旧实现会「改写」内容的两种输入

def test_末行没有换行符_新旧截断结果一致(tmp_path):
    """末行缺换行的转录(非线上格式:实测 113/113 都以换行结尾):新旧结果一致。

    我起初以为这里会有行为差异——「旧实现 join 后统一补 \\n,新实现原样字节写回,
    所以新实现不补」。写下来一验发现是错的:保留的行各自带着自己的换行符,原样
    写回自然以 \\n 结尾;缺换行的只有**被截掉的那一行**。新旧完全一致。

    这条测试留着,是因为它记录了一次被测试纠正的错误推断——这类边界不该靠想。"""
    a = tmp_path / "old-work-p1" / "s.jsonl"
    b = tmp_path / "new-work-p1" / "s.jsonl"
    first = json.dumps(_user("一"), ensure_ascii=False)
    body = first + "\n" + json.dumps(_user("二"), ensure_ascii=False)   # 末行无换行
    for p in (a, b):
        p.parent.mkdir(parents=True)
        p.write_text(body, encoding="utf-8")
    assert old.truncate_before_nth_user(a, 2) == new.truncate_before_nth_user(b, 2) == 1
    assert a.read_bytes() == b.read_bytes() == (first + "\n").encode("utf-8")


def test_唯一会截光全部行的情形_新旧一致(tmp_path):
    """截到第一条之前 = 一行都不留。旧实现留下 b"\\n"(join 空列表再补换行),
    新实现专门对齐了这个字节——CC 对「空文件」与「只有一个换行」是否同等对待
    没有验证过,不该顺手改变线上跑了很久的事实。"""
    a = tmp_path / "old-work-p1" / "s.jsonl"
    b = tmp_path / "new-work-p1" / "s.jsonl"
    for p in (a, b):
        _write(p, [_user("一"), _user("二")])
    assert old.truncate_before_nth_user(a, 1) == new.truncate_before_nth_user(b, 1) == 0
    assert a.read_bytes() == b.read_bytes() == b"\n"


def test_CRLF换行的转录_只读函数新旧一致(tmp_path):
    """CRLF 转录(非线上格式):只读的三个函数不能给出和旧实现不同的答案。"""
    a = tmp_path / "old-work-p1" / "s.jsonl"
    b = tmp_path / "new-work-p1" / "s.jsonl"
    body = "\r\n".join([json.dumps(_user("甲")), json.dumps(_tool_result()),
                        json.dumps(_user("乙"))]) + "\r\n"
    for p in (a, b):
        p.parent.mkdir(parents=True)
        p.write_bytes(body.encode("utf-8"))
    assert new.count_user_turns(b) == old.count_user_turns(a) == 2
    assert new.nth_user_text(b, 2) == old.nth_user_text(a, 2) == "乙"
    assert new.find_user_by_text(b, "乙") == old.find_user_by_text(a, "乙") == 2
