"""usage 扫描的 TTL 缓存(P0 修复):全量扫转录是 823ms 级重活,必须可缓存。

jsonl 是原地追加(不触发目录 mtime),故用时间窗而非 mtime 键——
用量视图容忍分钟级滞后,换来管理台打开零冻结。
"""
import json

import infrastructure.usage as u


def _write_jsonl(root, project_dir, session, lines):
    d = root / project_dir
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{session}.jsonl").write_text(
        "\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")


def _assistant(mid, input_tokens=1):
    return {"type": "assistant", "timestamp": "2026-10-17T00:00:00Z",
            "message": {"id": mid, "model": "claude-x",
                        "usage": {"input_tokens": input_tokens, "output_tokens": 2}}}


def test_ttl内二扫走缓存不再扫盘(tmp_path, monkeypatch):
    calls = []
    orig = u._scan_file
    monkeypatch.setattr(u, "_scan_file",
                        lambda p, k: (calls.append(p.name), orig(p, k))[1])
    _write_jsonl(tmp_path, "x-work-p1", "s1", [_assistant("m1")])
    u._cache.clear()

    r1 = u.scan_usage(tmp_path, ttl_sec=60)
    r2 = u.scan_usage(tmp_path, ttl_sec=60)

    assert len(calls) == 1, "TTL 内第二次应命中缓存"
    assert r1 == r2 and r1[0].input_tokens == 1
    assert r1 is not r2, "缓存返回副本,防调用方原地改脏缓存"


def test_ttl过期后重扫_拿到追加数据(tmp_path):
    _write_jsonl(tmp_path, "x-work-p1", "s1", [_assistant("m1")])
    u._cache.clear()
    assert len(u.scan_usage(tmp_path, ttl_sec=0)) == 1  # ttl=0 必 miss

    _write_jsonl(tmp_path, "x-work-p1", "s1", [_assistant("m1"), _assistant("m2")])
    r2 = u.scan_usage(tmp_path, ttl_sec=0)  # 重扫拿到同 message.id 末行 + 新行

    assert {r.req_id for r in r2} == {"m1", "m2"}


def test_目录不存在与缓存键按root隔离(tmp_path):
    u._cache.clear()
    assert u.scan_usage(tmp_path / "nope") == []
    _write_jsonl(tmp_path / "a", "x-work-p1", "s1", [_assistant("m1")])
    _write_jsonl(tmp_path / "b", "y-work-p2", "s2", [_assistant("m2")])
    u._cache.clear()
    ra = u.scan_usage(tmp_path / "a", ttl_sec=60)
    rb = u.scan_usage(tmp_path / "b", ttl_sec=60)
    assert [r.session_id for r in ra] == ["s1"]
    assert [r.session_id for r in rb] == ["s2"]
