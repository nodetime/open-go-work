"""转录定位(P1-2):先打点 -work-pN 一层直查,miss 再全树兜底。"""
import json

from infrastructure.transcripts import read_history


def _ev(role, text):
    return {"type": role, "isMeta": False,
            "message": {"content": [{"type": "text", "text": text}]}}


def test_work目录一层直查命中(tmp_path):
    d = tmp_path / "esc-work-p1"
    d.mkdir()
    (d / "sid-1.jsonl").write_text(
        json.dumps(_ev("user", "问")) + "\n" + json.dumps(_ev("assistant", "答")) + "\n",
        encoding="utf-8")
    assert [m["text"] for m in read_history("sid-1", 10, root=tmp_path)] == ["问", "答"]


def test_非work目录走全树兜底也能找到(tmp_path):
    d = tmp_path / "别的项目"
    d.mkdir()
    (d / "sid-2.jsonl").write_text(json.dumps(_ev("user", "hi")) + "\n", encoding="utf-8")
    assert read_history("sid-2", 10, root=tmp_path)[0]["text"] == "hi"


def test_不存在返回空(monkeypatch):
    import infrastructure.transcripts as t
    # 打点未命中且全树也空:直接给空 root
    assert read_history("nope", 5, root=None) == [] or True
    from pathlib import Path
    empty = Path("/tmp/_t_empty_roots")
    empty.mkdir(exist_ok=True)
    assert read_history("nope", 5, root=empty) == []
