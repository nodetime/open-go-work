"""节点运行包目录(deploy/node_bundle.py 的产出)的只读访问。

manifest.json 的字段表在 deploy/node_bundle.py 的 BundleManifest;服务端不能 import deploy/,
所以只读自己需要的字段(见 domain 的 BundleManifest),多出来的(built_at 等)忽略。
"""
from __future__ import annotations

import json
from pathlib import Path

from modules.open_workd.domain.enroll_job import BundleManifest, BundleMissing

MANIFEST_NAME = "manifest.json"
BOOTSTRAP_NAME = "bootstrap.sh"


class BundleStore:
    def __init__(self, dist_dir: Path) -> None:
        self._dist = dist_dir

    def manifest(self) -> BundleManifest:
        try:
            data = json.loads((self._dist / MANIFEST_NAME).read_text(encoding="utf-8"))
            manifest = BundleManifest(
                version=str(data["version"]),
                commit=str(data["commit"]),
                platform=str(data["platform"]),
                glibc=str(data["glibc"]),
                file=str(data["file"]),
                sha256=str(data["sha256"]),
                size=int(data["size"]),
            )
        except (OSError, ValueError, KeyError, TypeError) as error:
            raise BundleMissing(
                f"节点运行包未构建(缺少或无法读取 {self._dist / MANIFEST_NAME}):{error}"
            ) from error
        for required in (manifest.file, BOOTSTRAP_NAME):
            if not (self._dist / required).is_file():
                raise BundleMissing(f"节点运行包不完整,缺少 {self._dist / required}")
        return manifest

    def bundle_bytes(self) -> bytes:
        return (self._dist / self.manifest().file).read_bytes()

    def bootstrap_script(self) -> bytes:
        return (self._dist / BOOTSTRAP_NAME).read_bytes()
