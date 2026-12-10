"""技能包同步:哈希口径(与节点侧同一黄金值)、相同不重传、差异整包下发、超限、hello 触发。"""
from __future__ import annotations

import base64
import os
from pathlib import Path
from typing import Any

import pytest
from test_open_workd_server import hello_params, make_env, rpc

from modules.open_workd.application.pack_sync import PackSyncService
from modules.open_workd.domain import packs as packs_domain
from modules.open_workd.domain.node import RpcRemoteError
from modules.open_workd.domain.packs import PackFile, PackTooLarge, collect_pack_files, pack_digest

# 与 apps/open-workd/tests/packs.test.ts 共用:三文件乱序输入的哈希
GOLDEN_DIGEST = "13ceeeeb5d71ab4f14d965355b63d3157084a818a4b0c53b4758098b257c4bc0"


def golden_files() -> list[PackFile]:
    return [
        PackFile("b/two.txt", 0o644, b"two"),
        PackFile("a.sh", 0o755, b"echo hi\n"),
        PackFile("empty", 0o600, b""),
    ]


class FakeNode:
    """记录控制面发来的请求;manifest 返回预置哈希。"""

    def __init__(self, manifest: dict[str, str] | None = None, fail_put: bool = False) -> None:
        self.manifest = manifest or {}
        self.fail_put = fail_put
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def request(
        self, node_id: int, method: str, params: dict[str, Any], timeout: float
    ) -> Any:
        self.calls.append((method, params))
        if method == "packs.manifest":
            return {"packs": [{"name": n, "sha256": h} for n, h in self.manifest.items()]}
        if self.fail_put:
            raise RpcRemoteError(-32603, "boom")
        return {"ok": True}


def make_pack(root: Path, name: str = "platform") -> Path:
    pack = root / name
    (pack / "skills").mkdir(parents=True)
    (pack / "skills" / "a.md").write_text("alpha")
    script = pack / "run.sh"
    script.write_text("#!/bin/sh\n")
    os.chmod(script, 0o755)
    return pack


def test_should_match_golden_when_digesting_unordered_files() -> None:
    assert pack_digest(golden_files()) == GOLDEN_DIGEST


def test_should_ignore_pycache_and_symlinks_when_collecting(tmp_path: Path) -> None:
    pack = make_pack(tmp_path)
    (pack / "__pycache__").mkdir()
    (pack / "__pycache__" / "x.pyc").write_bytes(b"x")
    (pack / "link").symlink_to(pack / "run.sh")
    assert [f.path for f in collect_pack_files(pack)] == ["run.sh", "skills/a.md"]


def test_should_raise_when_pack_exceeds_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pack = make_pack(tmp_path)
    monkeypatch.setattr(packs_domain, "PACK_MAX_BYTES", 4)
    with pytest.raises(PackTooLarge):
        collect_pack_files(pack)


@pytest.mark.asyncio
async def test_should_not_push_when_hash_matches(tmp_path: Path) -> None:
    pack = make_pack(tmp_path)
    digest = pack_digest(collect_pack_files(pack))
    node = FakeNode({"platform": digest})
    service = PackSyncService(lambda: {"platform": pack}, node.request)
    assert await service.sync(1) == []
    assert [m for m, _ in node.calls] == ["packs.manifest"]


@pytest.mark.asyncio
async def test_should_push_whole_pack_when_hash_differs(tmp_path: Path) -> None:
    pack = make_pack(tmp_path)
    node = FakeNode({"platform": "0" * 64})
    service = PackSyncService(lambda: {"platform": pack}, node.request)
    assert await service.sync(1) == ["platform"]
    method, params = node.calls[-1]
    assert method == "packs.put"
    assert params["sha256"] == pack_digest(collect_pack_files(pack))
    by_path = {f["path"]: f for f in params["files"]}
    assert base64.b64decode(by_path["skills/a.md"]["data_base64"]) == b"alpha"
    assert by_path["run.sh"]["mode"] == 0o755


@pytest.mark.asyncio
async def test_should_push_when_node_has_no_such_pack(tmp_path: Path) -> None:
    pack = make_pack(tmp_path)
    node = FakeNode()
    assert await PackSyncService(lambda: {"platform": pack}, node.request).sync(1) == ["platform"]


@pytest.mark.asyncio
async def test_should_skip_oversized_pack_without_calling_node(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pack = make_pack(tmp_path)
    monkeypatch.setattr(packs_domain, "PACK_MAX_BYTES", 4)
    node = FakeNode()
    assert await PackSyncService(lambda: {"platform": pack}, node.request).sync(1) == []
    assert node.calls == []


@pytest.mark.asyncio
async def test_should_report_nothing_pushed_when_put_fails(tmp_path: Path) -> None:
    pack = make_pack(tmp_path)
    node = FakeNode(fail_put=True)
    assert await PackSyncService(lambda: {"platform": pack}, node.request).sync(1) == []


def test_should_request_manifest_after_hello_when_pack_sync_configured(tmp_path: Path) -> None:
    pack = make_pack(tmp_path / "packs")
    for env in make_env(tmp_path):
        service: Any = env.service
        service._sessions._packs = PackSyncService(
            lambda: {"platform": pack}, service.registry.request
        )
        node = env.enroll()
        with env.online(node) as ws:
            reply = rpc(ws, "hello-1", "node.hello", hello_params())
            assert reply["result"]["accepted"] is True
            manifest = ws.receive_json()
            assert manifest["method"] == "packs.manifest"
            ws.send_json({"jsonrpc": "2.0", "id": manifest["id"], "result": {"packs": []}})
            put = ws.receive_json()
            assert put["method"] == "packs.put"
            assert put["params"]["name"] == "platform"
            ws.send_json({"jsonrpc": "2.0", "id": put["id"], "result": {"ok": True}})


