"""远端转录副本:按会话从节点增量同步 CC 转录到控制面,回退截断在节点上执行并同步副本。"""
from __future__ import annotations

import asyncio
import base64
from pathlib import Path
from typing import Any

import pytest

from domain.execution import RemoteUnsupported
from modules.open_workd.application.remote_transcripts import RemoteTranscriptMirror
from modules.open_workd.application.rpc import ERROR_METHOD_NOT_FOUND
from modules.open_workd.domain.node import RpcRemoteError
from modules.open_workd.domain.protocol import ERROR_TRANSCRIPT_CHANGED

SID = "3f2b8c1e-9a4d-4e7b-b1c2-5d6e7f8a9b0c"
MAIN = f"{SID}.jsonl"
JOURNAL = f"{SID}/subagents/workflows/wf_r1/journal.jsonl"
AGENT = f"{SID}/subagents/agent-x1.jsonl"
CWD = "/srv/work/app"


class FakeNode:
    """内存里的节点转录区:按协议形状应答 transcript.* 并记录每次读取的区间。"""

    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.reads: list[tuple[str, int, int]] = []
        self.truncates: list[dict[str, Any]] = []
        self.missing_methods: set[str] = set()

    async def request(self, method: str, params: dict[str, Any], timeout: float) -> Any:
        if method in self.missing_methods:
            raise RpcRemoteError(ERROR_METHOD_NOT_FOUND, f"method not found: {method}")
        assert params["cwd"] == CWD and params["session_id"] == SID
        if method == "transcript.list":
            files = [
                {"rel": rel, "size": len(data), "mtime_ms": 0}
                for rel, data in self.files.items()
            ]
            return {"files": files, "truncated": False}
        if method == "transcript.read":
            data = self.files[params["rel"]]
            start, length = params["offset"], params["length"]
            self.reads.append((params["rel"], start, length))
            chunk = data[start:start + length]
            return {"data_base64": base64.b64encode(chunk).decode(), "total_size": len(data)}
        if method == "transcript.truncate":
            self.truncates.append(params)
            data = self.files[MAIN]
            if len(data) != params["expected_size"]:
                raise RpcRemoteError(ERROR_TRANSCRIPT_CHANGED, "changed")
            self.files[MAIN] = data[:params["length"]] if params["length"] else b"\n"
            return {"ok": True}
        raise AssertionError(f"unexpected method {method}")


def _session(tmp_path: Path, node: FakeNode) -> Any:
    mirror = RemoteTranscriptMirror(lambda node_id: node, tmp_path / "mirror")
    return mirror.session(node_id=1, project_id=5, cwd=CWD, session_id=SID)


def test_should_copy_every_listed_file_when_syncing_all(tmp_path: Path) -> None:
    node = FakeNode()
    node.files = {MAIN: b'{"a":1}\n', AGENT: b"{}\n", JOURNAL: b"{}\n{}\n"}
    session = _session(tmp_path, node)
    main = asyncio.run(session.sync_all())
    assert main == session.main_path
    assert main is not None and main.read_bytes() == b'{"a":1}\n'
    assert (session.area / AGENT).read_bytes() == b"{}\n"
    assert (session.area / JOURNAL).read_bytes() == b"{}\n{}\n"


def test_should_name_the_area_so_usage_attribution_finds_the_project(tmp_path: Path) -> None:
    session = _session(tmp_path, FakeNode())
    assert session.area.name.endswith("-work-p5")
    assert session.area.parent == tmp_path / "mirror"


def test_should_read_only_the_appended_bytes_when_syncing_again(tmp_path: Path) -> None:
    node = FakeNode()
    node.files = {MAIN: b"one\n"}
    session = _session(tmp_path, node)
    asyncio.run(session.sync_main())
    node.files[MAIN] = b"one\ntwo\n"
    node.reads.clear()
    asyncio.run(session.sync_main())
    assert session.main_path.read_bytes() == b"one\ntwo\n"
    appended = [read for read in node.reads if read[1] >= 4]
    assert appended == [(MAIN, 4, 4)]


def test_should_recopy_from_scratch_when_the_remote_file_shrank(tmp_path: Path) -> None:
    node = FakeNode()
    node.files = {MAIN: b"one\ntwo\n"}
    session = _session(tmp_path, node)
    asyncio.run(session.sync_main())
    node.files[MAIN] = b"new\n"
    asyncio.run(session.sync_main())
    assert session.main_path.read_bytes() == b"new\n"


def test_should_recopy_from_scratch_when_the_copied_tail_no_longer_matches(
    tmp_path: Path,
) -> None:
    node = FakeNode()
    node.files = {MAIN: b"one\n"}
    session = _session(tmp_path, node)
    asyncio.run(session.sync_main())
    node.files[MAIN] = b"ONE\nmore\n"
    asyncio.run(session.sync_main())
    assert session.main_path.read_bytes() == b"ONE\nmore\n"


def test_should_skip_session_artifacts_when_syncing_only_the_main_transcript(
    tmp_path: Path,
) -> None:
    node = FakeNode()
    node.files = {MAIN: b"m\n", AGENT: b"a\n"}
    session = _session(tmp_path, node)
    asyncio.run(session.sync_main())
    assert session.main_path.exists()
    assert not (session.area / AGENT).exists()


def test_should_copy_only_workflow_artifacts_when_syncing_workflow(tmp_path: Path) -> None:
    node = FakeNode()
    node.files = {MAIN: b"m\n", AGENT: b"a\n", JOURNAL: b"j\n"}
    session = _session(tmp_path, node)
    asyncio.run(session.sync_workflow())
    assert (session.area / JOURNAL).read_bytes() == b"j\n"
    assert not session.main_path.exists()
    assert not (session.area / AGENT).exists()


def test_should_return_none_when_the_node_has_no_main_transcript(tmp_path: Path) -> None:
    session = _session(tmp_path, FakeNode())
    assert asyncio.run(session.sync_main()) is None


def test_should_not_duplicate_bytes_when_two_syncs_overlap(tmp_path: Path) -> None:
    node = FakeNode()
    node.files = {MAIN: b"x" * 10_000 + b"\n"}
    session = _session(tmp_path, node)

    async def both() -> None:
        await asyncio.gather(session.sync_main(), session.sync_main())

    asyncio.run(both())
    assert session.main_path.read_bytes() == node.files[MAIN]


def test_should_cut_the_node_and_the_copy_when_the_size_still_matches(tmp_path: Path) -> None:
    node = FakeNode()
    node.files = {MAIN: b"keep\ndrop\n"}
    session = _session(tmp_path, node)
    asyncio.run(session.sync_main())
    assert asyncio.run(session.truncate(expected_size=10, length=5)) is True
    assert node.files[MAIN] == b"keep\n"
    assert session.main_path.read_bytes() == b"keep\n"
    assert node.truncates == [{"cwd": CWD, "session_id": SID, "expected_size": 10, "length": 5}]


def test_should_leave_one_newline_in_the_copy_when_cutting_to_zero(tmp_path: Path) -> None:
    node = FakeNode()
    node.files = {MAIN: b"only\n"}
    session = _session(tmp_path, node)
    asyncio.run(session.sync_main())
    assert asyncio.run(session.truncate(expected_size=5, length=0)) is True
    assert session.main_path.read_bytes() == b"\n"


def test_should_report_false_and_keep_the_copy_when_the_node_says_the_transcript_changed(
    tmp_path: Path,
) -> None:
    node = FakeNode()
    node.files = {MAIN: b"keep\ndrop\n"}
    session = _session(tmp_path, node)
    asyncio.run(session.sync_main())
    node.files[MAIN] = b"keep\ndrop\nlate\n"
    assert asyncio.run(session.truncate(expected_size=10, length=5)) is False
    assert session.main_path.read_bytes() == b"keep\ndrop\n"


def test_should_raise_remote_unsupported_when_the_node_predates_transcript_methods(
    tmp_path: Path,
) -> None:
    node = FakeNode()
    node.missing_methods = {"transcript.list"}
    session = _session(tmp_path, node)
    with pytest.raises(RemoteUnsupported):
        asyncio.run(session.sync_main())


def test_should_reject_a_listed_path_that_escapes_the_session_area(tmp_path: Path) -> None:
    node = FakeNode()
    node.files = {f"{SID}/../../evil.jsonl": b"x\n"}
    session = _session(tmp_path, node)
    asyncio.run(session.sync_all())
    assert not (tmp_path / "evil.jsonl").exists()
    assert not any((tmp_path / "mirror").rglob("evil.jsonl"))


def test_should_refuse_a_session_id_that_is_not_a_uuid(tmp_path: Path) -> None:
    mirror = RemoteTranscriptMirror(lambda node_id: FakeNode(), tmp_path / "mirror")
    with pytest.raises(RemoteUnsupported):
        mirror.session(node_id=1, project_id=5, cwd=CWD, session_id="../../escape")


def test_should_delete_the_session_copy_when_the_session_is_forgotten(tmp_path: Path) -> None:
    node = FakeNode()
    node.files = {MAIN: b"m\n", AGENT: b"a\n"}
    mirror = RemoteTranscriptMirror(lambda node_id: node, tmp_path / "mirror")
    session = mirror.session(node_id=1, project_id=5, cwd=CWD, session_id=SID)
    asyncio.run(session.sync_all())
    other = session.area / "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee.jsonl"
    other.write_bytes(b"keep\n")
    asyncio.run(mirror.forget_session(node_id=1, project_id=5, session_id=SID))
    assert not session.main_path.exists()
    assert not session.session_dir.exists()
    assert other.read_bytes() == b"keep\n"


def test_should_delete_the_whole_project_copy_when_the_project_is_forgotten(
    tmp_path: Path,
) -> None:
    node = FakeNode()
    node.files = {MAIN: b"m\n"}
    mirror = RemoteTranscriptMirror(lambda node_id: node, tmp_path / "mirror")
    session = mirror.session(node_id=1, project_id=5, cwd=CWD, session_id=SID)
    asyncio.run(session.sync_main())
    neighbour = tmp_path / "mirror" / "node1-work-p6"
    neighbour.mkdir(parents=True)
    asyncio.run(mirror.forget_project(node_id=1, project_id=5))
    assert not session.area.exists()
    assert neighbour.exists()


def test_should_do_nothing_when_forgetting_a_copy_that_never_existed(tmp_path: Path) -> None:
    mirror = RemoteTranscriptMirror(lambda node_id: FakeNode(), tmp_path / "mirror")
    asyncio.run(mirror.forget_session(node_id=1, project_id=5, session_id=SID))
    asyncio.run(mirror.forget_project(node_id=1, project_id=5))
    assert not (tmp_path / "mirror").exists()
