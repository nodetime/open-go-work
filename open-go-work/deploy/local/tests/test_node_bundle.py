"""deploy/node_bundle.py:节点运行包构建(manifest + tar.gz + 引导脚本)。

npm install 在这里一律用替身:真装要联网并现场编译 node-pty,单测不该依赖它。
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import tarfile
from pathlib import Path

import pytest

DEPLOY = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(DEPLOY))

import node_bundle  # noqa: E402

PROTOCOL_LINK = "node_modules/@ogw/open-workd-protocol"


def _make_repo(root: Path) -> Path:
    app = root / "apps" / "open-workd"
    (app / "src").mkdir(parents=True)
    (app / "drizzle").mkdir()
    (app / "install").mkdir()
    (app / "package.json").write_text(
        json.dumps({
            "name": "open-workd", "version": "0.1.0",
            "dependencies": {"@ogw/open-workd-protocol": "file:../../packages/open-workd-protocol"},
        }),
        encoding="utf-8",
    )
    (app / "src" / "cli.ts").write_text("export {}\n", encoding="utf-8")
    (app / "drizzle" / "x.sql").write_text("select 1;\n", encoding="utf-8")
    (app / "install" / "bootstrap.sh").write_text("main() { :; }\nmain \"$@\"\n", encoding="utf-8")
    protocol = root / "packages" / "open-workd-protocol"
    (protocol / "src").mkdir(parents=True)
    (protocol / "package.json").write_text('{"name": "@ogw/open-workd-protocol"}', encoding="utf-8")
    (protocol / "src" / "index.ts").write_text("export const x = 1\n", encoding="utf-8")
    return root


class FakeInstall:
    """模拟 npm install 的产出:node_modules 里有个普通依赖,协议包是指向 vendor 的相对符号链接。"""

    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, stage: Path) -> None:
        self.calls += 1
        (stage / "node_modules" / "zod").mkdir(parents=True)
        (stage / "node_modules" / "zod" / "index.js").write_text("//zod\n", encoding="utf-8")
        link = stage / PROTOCOL_LINK
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to("../../vendor/protocol")


def _build(tmp_path: Path, install=None):  # type: ignore[no-untyped-def]
    repo = _make_repo(tmp_path / "repo")
    out = tmp_path / "dist"
    manifest = node_bundle.build_bundle(repo, out, install=install or FakeInstall())
    return repo, out, manifest


def test_should_write_manifest_with_sha256_matching_tarball_when_built(tmp_path: Path) -> None:
    _, out, manifest = _build(tmp_path)
    tarball = out / manifest.file
    assert manifest.sha256 == hashlib.sha256(tarball.read_bytes()).hexdigest()
    assert manifest.size == tarball.stat().st_size
    assert manifest.platform.startswith("linux-")
    assert json.loads((out / "manifest.json").read_text(encoding="utf-8"))["sha256"] == manifest.sha256


def test_should_include_src_drizzle_and_keep_protocol_outside_node_modules_when_built(
    tmp_path: Path,
) -> None:
    """Node 不对 node_modules 下的 .ts 做类型剥离:协议包必须留在 vendor/,node_modules 里只放链接。"""
    _, out, manifest = _build(tmp_path)
    with tarfile.open(out / manifest.file) as archive:
        names = set(archive.getnames())
        link = archive.getmember(f"open-workd/{PROTOCOL_LINK}")
    assert {"open-workd/src/cli.ts", "open-workd/drizzle/x.sql"} <= names
    assert {"open-workd/vendor/protocol/package.json", "open-workd/vendor/protocol/src/index.ts"} <= names
    assert link.issym()
    assert link.linkname == "../../vendor/protocol"


def test_should_copy_bootstrap_script_next_to_manifest_when_built(tmp_path: Path) -> None:
    repo, out, _ = _build(tmp_path)
    source = repo / "apps" / "open-workd" / "install" / "bootstrap.sh"
    assert (out / "bootstrap.sh").read_bytes() == source.read_bytes()


def test_should_skip_install_when_source_digest_unchanged(tmp_path: Path) -> None:
    repo, out, first = _build(tmp_path)
    install = FakeInstall()
    second = node_bundle.build_bundle(repo, out, install=install)
    assert install.calls == 0
    assert second.sha256 == first.sha256


def test_should_rebuild_when_source_changes(tmp_path: Path) -> None:
    repo, out, first = _build(tmp_path)
    (repo / "apps" / "open-workd" / "src" / "cli.ts").write_text("export const y = 2\n", encoding="utf-8")
    install = FakeInstall()
    second = node_bundle.build_bundle(repo, out, install=install)
    assert install.calls == 1
    assert second.source_digest != first.source_digest


def test_should_leave_no_manifest_or_tarball_when_install_fails(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path / "repo")
    out = tmp_path / "dist"

    def boom(stage: Path) -> None:
        raise RuntimeError("npm exploded")

    with pytest.raises(RuntimeError):
        node_bundle.build_bundle(repo, out, install=boom)
    leftovers = [p.name for p in out.glob("*")] if out.exists() else []
    assert not [n for n in leftovers if n == "manifest.json" or n.endswith((".tar.gz", ".tmp"))]


def test_should_skip_and_return_0_when_system_is_not_linux(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    repo = _make_repo(tmp_path / "repo")
    out = tmp_path / "dist"
    monkeypatch.setattr(node_bundle.platform, "system", lambda: "Darwin")
    code = node_bundle.main(["--repo-root", str(repo), "--out", str(out)])
    assert code == 0
    assert not out.exists() or not list(out.iterdir())


def test_should_return_1_when_build_raises(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    repo = _make_repo(tmp_path / "repo")
    monkeypatch.setattr(node_bundle, "npm_install", lambda stage: (_ for _ in ()).throw(
        RuntimeError("no network")))
    assert node_bundle.main(["--repo-root", str(repo), "--out", str(tmp_path / "dist")]) == 1


def test_should_make_tarball_members_owner_independent_when_built(tmp_path: Path) -> None:
    """远端解压后属主应是登录用户而不是控制面的构建用户。"""
    _, out, manifest = _build(tmp_path)
    with tarfile.open(out / manifest.file) as archive:
        owners = {(m.uid, m.gid, m.uname, m.gname) for m in archive.getmembers()}
    assert owners == {(0, 0, "", "")}
    assert os.path.exists(out / "manifest.json")


def test_should_rebuild_when_bootstrap_script_changes(tmp_path: Path) -> None:
    """引导脚本也是运行包的一部分:只改它不重建,dist 里会一直是旧脚本,修复发版后不生效。"""
    repo, out, first = _build(tmp_path)
    script = repo / "apps" / "open-workd" / "install" / "bootstrap.sh"
    script.write_text("main() { echo NEW; }\nmain \"$@\"\n", encoding="utf-8")
    second = node_bundle.build_bundle(repo, out, install=FakeInstall())
    assert second.source_digest != first.source_digest
    assert (out / "bootstrap.sh").read_text(encoding="utf-8") == script.read_text(encoding="utf-8")
