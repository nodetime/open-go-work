"""transcripts:删除转录(tmp_path 隔离,不碰真实 ~/.claude)。"""
from pathlib import Path

from infrastructure.transcripts import delete_transcript


def test_删除已存在的转录(tmp_path: Path):
    f = tmp_path / "-w-1" / "sid-x.jsonl"
    f.parent.mkdir()
    f.write_text("{}\n", encoding="utf-8")
    assert delete_transcript("sid-x", root=tmp_path) is True
    assert not f.exists()


def test_未命中返回False(tmp_path: Path):
    assert delete_transcript("sid-none", root=tmp_path) is False
