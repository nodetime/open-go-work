"""远端引导脚本 apps/open-workd/install/bootstrap.sh。

真的用 `sh -s -- <子命令>` 跑脚本(和控制面经 SSH 的用法一致),但 PATH 只给两样东西:
  * stubs/:每个测试按需放假的 node / nvm / curl / getconf ...
  * farm/:真实基础工具(sed、awk、tar ...)的符号链接,刻意不含 node、xz、curl,
    否则开发机自己装的 Node 会污染「找不到 Node」这类场景。
"""

from __future__ import annotations

import hashlib
import os
import platform
import shutil
import stat
import subprocess
import tarfile
import time
from dataclasses import dataclass, field
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[4]
SCRIPT = REPO / "apps" / "open-workd" / "install" / "bootstrap.sh"
BASE_TOOLS = (
    "sh",
    "uname",
    "sed",
    "awk",
    "grep",
    "tr",
    "cut",
    "head",
    "tail",
    "mkdir",
    "rm",
    "mv",
    "cp",
    "cat",
    "tar",
    "gzip",
    "id",
    "dirname",
    "basename",
    "sha256sum",
    "mktemp",
    "ln",
    "chmod",
    "sleep",
    "timeout",
    "wc",
    "sort",
    "env",
    "ldd",
    "readlink",
    "touch",
)
ARCH_NAMES = {"x86_64": "x64", "amd64": "x64", "aarch64": "arm64", "arm64": "arm64"}
HOST_ARCH = ARCH_NAMES[platform.machine().lower()]
PLATFORM = f"linux-{HOST_ARCH}"
NODE_TARBALL = f"node-v24.9.0-linux-{HOST_ARCH}.tar.gz"
DIST_BASE = "https://dist.test/dist"
MIRROR_BASE = "https://mirror.test/mirror"

NODE_STUB = """#!/bin/sh
case "$*" in
  *versions.node*) echo "{version}" ;;
  *execPath*) echo "{exec_path}" ;;
esac
"""
CURL_STUB = """#!/bin/sh
dest=""; url=""
while [ $# -gt 0 ]; do
  case "$1" in -o) dest=$2; shift 2 ;; -*) shift ;; *) url=$1; shift ;; esac
done
host=${url#https://}; host=${host%%/*}; rest=${url#https://$host}
echo "$url" >> "$FAKE_CURL_LOG"
case " $FAKE_CURL_FAIL_HOSTS " in *" $host "*) exit 7 ;; esac
[ -f "$FAKE_CURL_ROOT/$host$rest" ] || exit 22
cp "$FAKE_CURL_ROOT/$host$rest" "$dest"
"""
FAKE_SHELL = """#!/bin/sh
# 模拟用户的交互式登录 shell:rc 文件会改 PATH、还会往标准输出打印横幅(不带换行)
[ "$1" = "-ilc" ] || exit 2
[ -n "$FAKE_SHELL_IGNORE_TERM" ] && { trap '' TERM; sleep 30; }
[ -n "$FAKE_SHELL_HANG" ] && sleep 30
printf 'banner-from-rc '
PATH="$FAKE_RC_PATH:$PATH"
exec /bin/sh -c "$2"
"""


def _write_exec(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@dataclass
class World:
    root: Path
    home: Path
    env_extra: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.ogw_home = self.home / ".open-workd"
        self.stubs = self.root / "stubs"
        self.rc_path = self.root / "rc-path"
        self.curl_root = self.root / "curl-root"
        self.curl_log = self.root / "curl.log"
        farm = self.root / "farm"
        farm.mkdir(parents=True)
        for tool in BASE_TOOLS:
            real = shutil.which(tool)
            if real:
                (farm / tool).symlink_to(real)
        self.stubs.mkdir()
        self.rc_path.mkdir()
        # getconf / uname 固定成可控值,和开发机真实系统无关
        _write_exec(self.stubs / "getconf", '#!/bin/sh\necho "glibc ${FAKE_GLIBC:-2.39}"\n')
        _write_exec(
            self.stubs / "uname",
            '#!/bin/sh\ncase "$1" in -s) echo "${FAKE_UNAME_S:-Linux}" ;; '
            '-m) echo "${FAKE_UNAME_M:-' + platform.machine() + '}" ;; esac\n',
        )
        _write_exec(self.root / "fakeshell", FAKE_SHELL)
        self.farm = farm

    # --- 夹具构造 ---
    def add_node(self, directory: Path, version: str, exec_path: str | None = None) -> Path:
        # exec_path 缺省 = 脚本自己的路径($0),即「候选路径就是真实路径」
        return _write_exec(
            directory / "node",
            NODE_STUB.format(version=version, exec_path=exec_path or "$0"),
        )

    def add_curl(self) -> None:
        _write_exec(self.stubs / "curl", CURL_STUB)
        self.curl_log.touch()

    def serve_node(self, *, tamper: bool = False) -> None:
        """在假 curl 的站点里放一个 Node 24 安装包(主源与镜像各一份)。"""
        work = self.root / "node-build"
        node = self.add_node(work / f"node-v24.9.0-linux-{HOST_ARCH}" / "bin", "24.9.0")
        assert node.exists()
        tarball = work / NODE_TARBALL
        with tarfile.open(tarball, "w:gz") as archive:
            archive.add(
                work / f"node-v24.9.0-linux-{HOST_ARCH}", arcname=f"node-v24.9.0-linux-{HOST_ARCH}"
            )
        listed = "0" * 64 if tamper else _sha256(tarball)
        for host, prefix in (("dist.test", "dist"), ("mirror.test", "mirror")):
            site = self.curl_root / host / prefix / "latest-v24.x"
            site.mkdir(parents=True, exist_ok=True)
            shutil.copy2(tarball, site / NODE_TARBALL)
            (site / "SHASUMS256.txt").write_text(
                f"{'1' * 64}  node-v24.9.0-darwin-arm64.tar.gz\n{listed}  {NODE_TARBALL}\n",
                encoding="utf-8",
            )

    def stage_bundle(self, dir_name: str = "0.1.0-abc1234") -> tuple[str, str]:
        source = self.root / "bundle-src" / "open-workd" / "src"
        source.mkdir(parents=True, exist_ok=True)
        (source / "cli.ts").write_text("export {}\n", encoding="utf-8")
        incoming = self.ogw_home / "incoming"
        incoming.mkdir(parents=True, exist_ok=True)
        bundle = incoming / "bundle.tar.gz"
        with tarfile.open(bundle, "w:gz") as archive:
            archive.add(self.root / "bundle-src" / "open-workd", arcname="open-workd")
        return dir_name, _sha256(bundle)

    # --- 运行 ---
    def run(
        self, *args: str, script: str | None = None, **env: str
    ) -> subprocess.CompletedProcess[str]:
        environment = {
            "PATH": f"{self.stubs}:{self.farm}",
            "HOME": str(self.home),
            "OGW_HOME": str(self.ogw_home),
            "SHELL": str(self.root / "fakeshell"),
            "FAKE_RC_PATH": str(self.rc_path),
            "FAKE_CURL_ROOT": str(self.curl_root),
            "FAKE_CURL_LOG": str(self.curl_log),
            "FAKE_CURL_FAIL_HOSTS": "",
            "OGW_NODE_DIST_BASE": DIST_BASE,
            "OGW_NODE_MIRROR_BASE": MIRROR_BASE,
            "OGW_PROBE_TIMEOUT": "2",
            **self.env_extra,
            **env,
        }
        text = SCRIPT.read_text(encoding="utf-8") if script is None else script
        return subprocess.run(
            [str(self.farm / "sh"), "-s", "--", *args],
            input=text,
            env=environment,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )

    def prepare(self, dir_name: str, sha: str, **env: str) -> subprocess.CompletedProcess[str]:
        return self.run("prepare", dir_name, sha, **env)


def parse(stdout: str) -> dict[str, str]:
    """协议行 -> {前缀: 余下文本}。同一前缀出现多次时取最后一次。"""
    found: dict[str, str] = {}
    for line in stdout.splitlines():
        if line.startswith("OGW-NODE "):
            found["node"] = line[len("OGW-NODE ") :]
        elif line.startswith("OGW-BUNDLE "):
            found["bundle"] = line[len("OGW-BUNDLE ") :]
    return found


@pytest.fixture
def world(tmp_path: Path) -> World:
    home = tmp_path / "home"
    home.mkdir()
    return World(tmp_path / "world", home)


# --- check ---


def test_should_pass_check_when_platform_and_glibc_are_supported(world: World) -> None:
    result = world.run("check", PLATFORM)
    assert result.returncode == 0, result.stdout
    assert "OGW-STEP preflight" in result.stdout


@pytest.mark.parametrize(
    ("env", "expected"),
    [
        ({"FAKE_UNAME_S": "Darwin"}, PLATFORM),
        ({"FAKE_UNAME_M": "armv7l"}, PLATFORM),
        ({}, "linux-arm64" if HOST_ARCH == "x64" else "linux-x64"),
        ({"FAKE_GLIBC": "2.17"}, PLATFORM),
    ],
    ids=["not-linux", "unknown-arch", "arch-mismatch", "old-glibc"],
)
def test_should_exit_4_and_log_diagnostics_when_platform_unsupported(
    world: World,
    env: dict[str, str],
    expected: str,
) -> None:
    result = world.run("check", expected, **env)
    assert result.returncode == 4
    assert "系统:" in result.stdout and "glibc=" in result.stdout


# --- Node 探测 ---


def test_should_use_path_node_when_version_is_24_or_higher(world: World) -> None:
    node = world.add_node(world.stubs, "24.1.0")
    dir_name, sha = world.stage_bundle()
    result = world.prepare(dir_name, sha)
    assert result.returncode == 0, result.stdout
    assert parse(result.stdout)["node"] == f"path={node} version=24.1.0 source=path"


def test_should_skip_old_path_node_and_use_login_shell_node(world: World) -> None:
    world.add_node(world.stubs, "20.11.0")
    rc_node = world.add_node(world.rc_path, "24.2.0")
    dir_name, sha = world.stage_bundle()
    result = world.prepare(dir_name, sha)
    assert result.returncode == 0, result.stdout
    assert parse(result.stdout)["node"] == f"path={rc_node} version=24.2.0 source=login-shell"


def test_should_find_node_24_via_nvm_when_default_node_is_older(world: World) -> None:
    world.add_node(world.stubs, "20.11.0")
    world.add_node(world.rc_path, "20.11.0")
    nvm_node = world.add_node(world.root / "nvm-versions", "24.3.0")
    _write_exec(world.rc_path / "nvm", f'#!/bin/sh\n[ "$1" = which ] && echo "{nvm_node}"\n')
    dir_name, sha = world.stage_bundle()
    result = world.prepare(dir_name, sha)
    assert result.returncode == 0, result.stdout
    assert parse(result.stdout)["node"] == f"path={nvm_node} version=24.3.0 source=nvm"


@pytest.mark.parametrize("manager", ["fnm", "volta"])
def test_should_find_node_via_fnm_and_volta(world: World, manager: str) -> None:
    managed = world.add_node(world.root / f"{manager}-versions", "24.4.0")
    _write_exec(world.rc_path / manager, f'#!/bin/sh\necho "{managed}"\n')
    dir_name, sha = world.stage_bundle()
    result = world.prepare(dir_name, sha)
    assert result.returncode == 0, result.stdout
    assert parse(result.stdout)["node"] == f"path={managed} version=24.4.0 source={manager}"


def test_should_ignore_noise_printed_by_rc_files_when_parsing_login_shell_output(
    world: World,
) -> None:
    """fakeshell 每次都先打印不带换行的横幅;横幅和哨兵在同一行也要能取出正确路径。"""
    rc_node = world.add_node(world.rc_path, "24.2.0")
    dir_name, sha = world.stage_bundle()
    result = world.prepare(dir_name, sha)
    assert "banner-from-rc" not in parse(result.stdout)["node"]
    assert parse(result.stdout)["node"].startswith(f"path={rc_node} ")


def test_should_continue_to_next_source_when_login_shell_hangs(world: World) -> None:
    world.add_node(world.ogw_home / "node" / "bin", "24.9.0")
    dir_name, sha = world.stage_bundle()
    result = world.prepare(dir_name, sha, FAKE_SHELL_HANG="1")
    assert result.returncode == 0, result.stdout
    assert parse(result.stdout)["node"].endswith("source=download")


# --- 下载 ---


def test_should_download_node_when_none_found_and_install_under_ogw_home(world: World) -> None:
    world.add_curl()
    world.serve_node()
    dir_name, sha = world.stage_bundle()
    result = world.prepare(dir_name, sha)
    assert result.returncode == 0, result.stdout
    installed = world.ogw_home / "node" / "bin" / "node"
    assert installed.exists()
    assert parse(result.stdout)["node"] == f"path={installed} version=24.9.0 source=download"


def test_should_fall_back_to_mirror_when_primary_unreachable(world: World) -> None:
    world.add_curl()
    world.serve_node()
    dir_name, sha = world.stage_bundle()
    result = world.prepare(dir_name, sha, FAKE_CURL_FAIL_HOSTS="dist.test")
    assert result.returncode == 0, result.stdout
    log = world.curl_log.read_text(encoding="utf-8")
    assert "dist.test" in log and "mirror.test" in log


def test_should_exit_6_when_checksum_mismatch(world: World) -> None:
    world.add_curl()
    world.serve_node(tamper=True)
    dir_name, sha = world.stage_bundle()
    result = world.prepare(dir_name, sha)
    assert result.returncode == 6
    assert not (world.ogw_home / "node" / "bin" / "node").exists()


def test_should_exit_6_when_no_node_and_no_download_tool(world: World) -> None:
    dir_name, sha = world.stage_bundle()
    assert world.prepare(dir_name, sha).returncode == 6


def test_should_reuse_downloaded_node_when_already_present(world: World) -> None:
    world.add_curl()
    world.serve_node()
    dir_name, sha = world.stage_bundle()
    assert world.prepare(dir_name, sha).returncode == 0
    (world.stubs / "curl").unlink()
    again = world.prepare(dir_name, sha)
    assert again.returncode == 0, again.stdout
    assert parse(again.stdout)["node"].endswith("source=download")


# --- 运行包 ---


def test_should_unpack_bundle_when_sha256_matches(world: World) -> None:
    world.add_node(world.stubs, "24.1.0")
    dir_name, sha = world.stage_bundle()
    result = world.prepare(dir_name, sha)
    target = world.ogw_home / "versions" / dir_name
    assert parse(result.stdout)["bundle"] == f"dir={target}"
    assert (target / "src" / "cli.ts").read_text(encoding="utf-8") == "export {}\n"
    assert (target / ".complete").read_text(encoding="utf-8").strip() == sha


def test_should_exit_1_when_bundle_sha256_mismatch(world: World) -> None:
    world.add_node(world.stubs, "24.1.0")
    dir_name, _sha = world.stage_bundle()
    result = world.prepare(dir_name, "f" * 64)
    assert result.returncode == 1
    assert not (world.ogw_home / "versions" / dir_name).exists()


def test_should_skip_unpack_when_complete_marker_matches(world: World) -> None:
    world.add_node(world.stubs, "24.1.0")
    dir_name, sha = world.stage_bundle()
    world.prepare(dir_name, sha)
    marker_file = world.ogw_home / "versions" / dir_name / "src" / "cli.ts"
    marker_file.write_text("edited after unpack\n", encoding="utf-8")
    world.prepare(dir_name, sha)
    assert marker_file.read_text(encoding="utf-8") == "edited after unpack\n"


def test_should_unpack_again_when_marker_belongs_to_a_different_bundle(world: World) -> None:
    """目录名 <版本>-<提交> 在工作区有未提交改动时会重名:靠标记里的 sha256 区分新旧。"""
    world.add_node(world.stubs, "24.1.0")
    dir_name, sha = world.stage_bundle()
    world.prepare(dir_name, sha)
    target = world.ogw_home / "versions" / dir_name
    (target / ".complete").write_text("0" * 64 + "\n", encoding="utf-8")
    (target / "src" / "cli.ts").write_text("stale\n", encoding="utf-8")
    world.prepare(dir_name, sha)
    assert (target / "src" / "cli.ts").read_text(encoding="utf-8") == "export {}\n"


@pytest.mark.parametrize(
    "args",
    [("prepare", "bad/name", "a" * 64), ("prepare", "0.1.0-abc", "not-hex"), ("nope",), ()],
    ids=["path-traversal-name", "bad-sha", "unknown-subcommand", "no-subcommand"],
)
def test_should_exit_2_when_arguments_invalid(world: World, args: tuple[str, ...]) -> None:
    assert world.run(*args).returncode == 2


# --- 安全与健壮性 ---


def test_should_not_execute_anything_when_script_is_truncated(world: World) -> None:
    text = SCRIPT.read_text(encoding="utf-8")
    result = world.run("check", PLATFORM, script=text[: len(text) // 2])
    assert result.returncode != 0
    assert "OGW-STEP" not in result.stdout
    assert not world.ogw_home.exists()


def test_should_work_when_home_contains_space(tmp_path: Path) -> None:
    """[RF-1] HOME 与 OGW_HOME 带空格时 check、prepare 都要成功,且产物都在该目录下。"""
    home = tmp_path / "my home dir"
    home.mkdir()
    spaced = World(tmp_path / "world", home)
    node = spaced.add_node(spaced.stubs, "24.1.0")
    assert spaced.run("check", PLATFORM).returncode == 0
    dir_name, sha = spaced.stage_bundle()
    result = spaced.prepare(dir_name, sha)
    assert result.returncode == 0, result.stdout
    assert parse(result.stdout)["node"] == f"path={node} version=24.1.0 source=path"
    assert (spaced.ogw_home / "versions" / dir_name / "src" / "cli.ts").is_file()
    assert os.access(spaced.ogw_home, os.W_OK)


def test_should_not_hang_when_login_shell_ignores_sigterm(world: World) -> None:
    """交互式 bash 默认忽略 SIGTERM:只发 TERM 的超时杀不掉它,prepare 会一直挂到任务超时。"""
    world.add_node(world.ogw_home / "node" / "bin", "24.9.0")
    dir_name, sha = world.stage_bundle()
    started = time.monotonic()
    result = world.prepare(dir_name, sha, FAKE_SHELL_IGNORE_TERM="1", OGW_PROBE_TIMEOUT="1")
    assert result.returncode == 0, result.stdout
    assert time.monotonic() - started < 30
    assert parse(result.stdout)["node"].endswith("source=download")


def test_should_report_resolved_exec_path_when_candidate_is_a_temporary_symlink(
    world: World,
) -> None:
    """fnm 的登录 shell 里 node 是按 shell 生成的临时链接;写进 unit 的必须是解析后的真实路径。"""
    real = world.add_node(world.root / "real" / "bin", "24.1.0")
    world.add_node(world.stubs, "24.1.0", exec_path=str(real))
    dir_name, sha = world.stage_bundle()
    result = world.prepare(dir_name, sha)
    assert parse(result.stdout)["node"] == f"path={real} version=24.1.0 source=path"
