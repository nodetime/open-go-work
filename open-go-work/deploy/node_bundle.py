#!/usr/bin/env python3
"""构建节点运行包:控制面经 SSH 把它推给远端机器,远端解压后就是一个可运行的 open-workd。

产物(apps/open-workd/dist/):
  manifest.json            版本、提交、平台、glibc、sha256、源码摘要
  open-workd-node.tar.gz   顶层目录 open-workd/{package.json, src/, drizzle/, vendor/protocol/, node_modules/}
  bootstrap.sh             远端引导脚本(从 apps/open-workd/install/ 复制,控制面只依赖 dist 一个目录)

两个不显然的约束:
  * 协议包必须留在 vendor/protocol 并在 node_modules 里做相对符号链接。Node 不对 node_modules
    路径下的 .ts 做类型剥离,而它按符号链接的真实路径判断,所以真实路径在 vendor/ 才能跑。
  * node-pty 在 Linux 没有预编译产物,npm install 时现场编译,产物绑定本机 glibc,
    所以运行包只能在 Linux 上构建,且平台等于构建机的平台。

系统 python3(3.8+)即可运行,不依赖服务端 venv。
用法:python3 deploy/node_bundle.py [--repo-root DIR] [--out DIR]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

TARBALL_NAME = "open-workd-node.tar.gz"
MANIFEST_NAME = "manifest.json"
BOOTSTRAP_NAME = "bootstrap.sh"
PROTOCOL_DEPENDENCY = "@ogw/open-workd-protocol"
PROTOCOL_VENDOR_DIR = "vendor/protocol"
_ARCH_NAMES = {"x86_64": "x64", "amd64": "x64", "aarch64": "arm64", "arm64": "arm64"}


@dataclass(frozen=True)
class BundleManifest:
    version: str
    commit: str
    built_at: str
    platform: str  # 如 "linux-x64"
    glibc: str
    file: str
    sha256: str
    size: int
    source_digest: str


def _app_dir(repo_root: Path) -> Path:
    return repo_root / "apps" / "open-workd"


def _protocol_dir(repo_root: Path) -> Path:
    return repo_root / "packages" / "open-workd-protocol"


def _source_files(repo_root: Path) -> list[Path]:
    """参与摘要的源码文件(排序后顺序稳定)。node_modules 不算:它是构建产物。"""
    app, protocol = _app_dir(repo_root), _protocol_dir(repo_root)
    # 引导脚本也是运行包的一部分:只改它也必须触发重建,否则 dist 里一直是旧脚本
    files = [
        app / "package.json", app / "package-lock.json", protocol / "package.json",
        app / "install" / "bootstrap.sh",
    ]
    for root in (app / "src", app / "drizzle", protocol / "src"):
        files.extend(p for p in root.rglob("*") if p.is_file())
    return sorted(p for p in files if p.is_file())


def source_digest(repo_root: Path) -> str:
    digest = hashlib.sha256()
    for path in _source_files(repo_root):
        digest.update(str(path.relative_to(repo_root)).encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def _platform_name() -> Optional[str]:
    arch = _ARCH_NAMES.get(platform.machine().lower())
    return f"linux-{arch}" if arch else None


def _glibc_version() -> Optional[str]:
    library, version = platform.libc_ver()
    return version if library == "glibc" and version else None


def _git_commit(repo_root: Path) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo_root), "rev-parse", "--short", "HEAD"],
        capture_output=True, text=True, check=False,
    )
    return result.stdout.strip() if result.returncode == 0 and result.stdout.strip() else "unknown"


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_manifest(out_dir: Path) -> Optional[BundleManifest]:
    try:
        data = json.loads((out_dir / MANIFEST_NAME).read_text(encoding="utf-8"))
        return BundleManifest(**data)
    except (OSError, ValueError, TypeError):
        # 缺失或损坏都等于「没有可复用的产物」,交给调用方重建
        return None


def _is_reusable(manifest: Optional[BundleManifest], out_dir: Path, digest: str) -> bool:
    if manifest is None or manifest.source_digest != digest:
        return False
    tarball = out_dir / manifest.file
    return tarball.is_file() and _sha256_file(tarball) == manifest.sha256 and (out_dir / BOOTSTRAP_NAME).is_file()


def npm_install(stage: Path) -> None:
    """在暂存目录装生产依赖。协议包已在 vendor/protocol,把依赖改写为指向它的 file: 链接。"""
    package_path = stage / "package.json"
    package = json.loads(package_path.read_text(encoding="utf-8"))
    package["dependencies"][PROTOCOL_DEPENDENCY] = f"file:./{PROTOCOL_VENDOR_DIR}"
    package_path.write_text(json.dumps(package, indent=2) + "\n", encoding="utf-8")
    # 不用 npm ci:改写过的 file: 路径与锁文件对不上,install 会顺手更新暂存区里的锁
    subprocess.run(
        ["npm", "install", "--omit=dev", "--no-audit", "--no-fund"],
        cwd=str(stage), check=True,
    )


def _reset_owner(info: tarfile.TarInfo) -> tarfile.TarInfo:
    # 远端解压后属主应是登录用户,不能带上控制面构建用户的 uid
    info.uid = info.gid = 0
    info.uname = info.gname = ""
    return info


def _stage_sources(repo_root: Path, stage: Path) -> None:
    app = _app_dir(repo_root)
    stage.mkdir(parents=True)
    shutil.copy2(app / "package.json", stage / "package.json")
    if (app / "package-lock.json").is_file():
        shutil.copy2(app / "package-lock.json", stage / "package-lock.json")
    shutil.copytree(app / "src", stage / "src")
    shutil.copytree(app / "drizzle", stage / "drizzle")
    # 协议包源码随包带上(只要 package.json 与 src/),node_modules 里的链接指向这里
    vendor = stage / PROTOCOL_VENDOR_DIR
    vendor.mkdir(parents=True)
    protocol = _protocol_dir(repo_root)
    shutil.copy2(protocol / "package.json", vendor / "package.json")
    shutil.copytree(protocol / "src", vendor / "src")


def build_bundle(
    repo_root: Path,
    out_dir: Path,
    *,
    install: Optional[Callable[[Path], None]] = None,
) -> BundleManifest:
    digest = source_digest(repo_root)
    existing = read_manifest(out_dir)
    if existing is not None and _is_reusable(existing, out_dir, digest):
        return existing

    platform_name, glibc = _platform_name(), _glibc_version()
    if platform_name is None or glibc is None:
        raise RuntimeError("节点运行包只能在 glibc 的 Linux(x64/arm64)上构建")
    run_install = install or npm_install
    version = json.loads((_app_dir(repo_root) / "package.json").read_text(encoding="utf-8"))["version"]

    with tempfile.TemporaryDirectory(prefix="ogw-node-bundle-") as scratch:
        stage = Path(scratch) / "open-workd"
        _stage_sources(repo_root, stage)
        run_install(stage)
        built = Path(scratch) / TARBALL_NAME
        # 不 dereference:协议包的符号链接要原样保留,见模块文档
        with tarfile.open(built, "w:gz") as archive:
            archive.add(stage, arcname="open-workd", filter=_reset_owner)
        manifest = BundleManifest(
            version=version, commit=_git_commit(repo_root),
            built_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            platform=platform_name, glibc=glibc, file=TARBALL_NAME,
            sha256=_sha256_file(built), size=built.stat().st_size, source_digest=digest,
        )
        _publish(out_dir, built, _app_dir(repo_root) / "install" / BOOTSTRAP_NAME, manifest)
    return manifest


def _publish(out_dir: Path, tarball: Path, bootstrap: Path, manifest: BundleManifest) -> None:
    """先写临时文件再原子改名,manifest 最后落:中途失败不会留下指向半成品的清单。"""
    if not bootstrap.is_file():
        raise FileNotFoundError(f"缺少引导脚本: {bootstrap}")
    out_dir.mkdir(parents=True, exist_ok=True)
    pending = []
    for source, name in ((tarball, TARBALL_NAME), (bootstrap, BOOTSTRAP_NAME)):
        temp = out_dir / f"{name}.tmp"
        shutil.copy2(source, temp)
        pending.append((temp, out_dir / name))
    manifest_temp = out_dir / f"{MANIFEST_NAME}.tmp"
    manifest_temp.write_text(json.dumps(asdict(manifest), indent=2) + "\n", encoding="utf-8")
    pending.append((manifest_temp, out_dir / MANIFEST_NAME))
    for temp, final in pending:
        temp.replace(final)


def main(argv: Optional[list[str]] = None) -> int:
    repo_default = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(description="构建 open-workd 节点运行包")
    parser.add_argument("--repo-root", type=Path, default=repo_default)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)
    out_dir = args.out or _app_dir(args.repo_root) / "dist"

    if platform.system() != "Linux":
        print("[SKIP] 节点运行包只在 Linux 控制面上构建;一键接入不可用,请用手动接入")
        return 0
    if _platform_name() is None or _glibc_version() is None:
        print("[SKIP] 本机不是 glibc 的 x64/arm64 Linux,不构建节点运行包")
        return 0
    try:
        manifest = build_bundle(args.repo_root, out_dir)
    except Exception as error:  # noqa: BLE001 - 发版脚本要把任何失败都归成一行可读原因
        print(f"[FAIL] 节点运行包构建失败: {type(error).__name__}: {error}", file=sys.stderr)
        return 1
    print(f"[PASS] 节点运行包 {manifest.version}-{manifest.commit} {manifest.platform} sha256={manifest.sha256[:12]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
