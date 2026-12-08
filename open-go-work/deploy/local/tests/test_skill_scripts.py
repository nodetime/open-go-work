"""部署技能脚本(.claude/skills/open-go-work-deploy/scripts):纯逻辑、Python 3.8 兼容、与 update.py 输出的耦合。

脚本要在全新服务器装 uv 之前用系统 python3 跑,所以它们以及它们 import 的 deploy/local 模块
都必须兼容 Python 3.8+(不能用 tomllib、match 等新特性)。
"""
from __future__ import annotations

import ast
import builtins
import importlib
import sys
from pathlib import Path

import pytest

LOCAL = Path(__file__).resolve().parents[1]
DEPLOY = LOCAL.parent
REPO = DEPLOY.parents[1]
SCRIPTS = REPO / ".claude" / "skills" / "open-go-work-deploy" / "scripts"
sys.path.insert(0, str(LOCAL))
sys.path.insert(0, str(SCRIPTS))
COMPAT_MODULES = [LOCAL / "stack_lib.py", LOCAL / "shell.py", LOCAL / "supervisor.py"]


@pytest.mark.parametrize("path", COMPAT_MODULES + sorted(SCRIPTS.glob("*.py")), ids=lambda p: p.name)
def test_should_parse_as_python38_when_run_by_system_python(path: Path) -> None:
    ast.parse(path.read_text(encoding="utf-8"), feature_version=(3, 8))


def test_should_import_stack_lib_without_tomllib(monkeypatch) -> None:
    """Python 3.10 没有 tomllib:stack_lib 只在解析 models.toml 时才需要它,import 不能失败。"""
    real_import = builtins.__import__

    def no_tomllib(name, *args, **kwargs):  # type: ignore[no-untyped-def]
        if name == "tomllib":
            raise ModuleNotFoundError("No module named 'tomllib'")
        return real_import(name, *args, **kwargs)

    monkeypatch.delitem(sys.modules, "stack_lib", raising=False)
    monkeypatch.setattr(builtins, "__import__", no_tomllib)
    module = importlib.import_module("stack_lib")
    assert module.REQUIREMENTS


# ---- preflight:依赖与版本检查 ----
def test_should_classify_machine_by_state_and_env() -> None:
    import preflight

    assert preflight.classify_machine(True, None) == preflight.MACHINE_OGW
    assert preflight.classify_machine(False, "OGW_ADMIN_KEY=x\nOGW_GATEWAY_KEY=y\n") == preflight.MACHINE_MANUAL
    assert preflight.classify_machine(False, "OGW_ADMIN_USER=admin\n") == preflight.MACHINE_FRESH
    assert preflight.classify_machine(False, None) == preflight.MACHINE_FRESH


@pytest.mark.parametrize(("output", "ok"), [("uv 0.11.3", True), ("uv 0.9.2", False), ("", False)])
def test_should_judge_version_against_requirement(output: str, ok: bool) -> None:
    import preflight
    from stack_lib import REQUIREMENTS

    uv = next(r for r in REQUIREMENTS if r.tool == "uv")
    assert preflight.judge(uv, output)[0] is ok


# ---- release:发版编排 ----
@pytest.mark.parametrize(("in_service", "mode", "unit_loaded", "route"), [
    (True, "systemd", True, "transient"),
    (False, None, True, "foreground"),
    (False, "process", False, "dev"),
    (True, None, False, "no-unit"),
])
def test_should_pick_release_route(in_service: bool, mode: str | None, unit_loaded: bool, route: str) -> None:
    import release

    assert release.decide_route(in_service, mode, unit_loaded) == route


def test_should_pull_before_running_new_update_script() -> None:
    """临时任务先拉代码再跑 update.py --skip-pull:执行的永远是新版发版脚本。"""
    import release

    lines = [line.strip() for line in release.build_release_script(delay_sec=60).splitlines()]
    assert lines[0] == "set -euo pipefail"
    assert 'test -z "$(git status --porcelain)"' in lines
    assert lines.index("git pull --ff-only") < lines.index("python3 deploy/update.py --skip-pull")


# ---- release:发版必要性判定(纯逻辑) ----
HEAD = "b07103c" + "0" * 33  # 本地 HEAD(40 位);/api/build 只给前 7 位
# 2026-12-08 实案:平台会话先手动 git pull 再发版,本地与 GitHub 持平,旧版脚本据此判
# 「无需发版」直接退出——而线上跑的还是上一个提交。有无待发版不能只看本地相对 GitHub,
# 还要看线上正在运行的版本。
@pytest.mark.parametrize(("behind", "running", "need", "why"), [
    (0, "b07103c", False, "代码已在线上,确实无需发版"),
    (0, "357316b", True, "代码已拉到磁盘但线上还是旧提交(实案)"),
    (0, None, True, "读不到线上版本:服务可能没起来,正是最需要发版的时候"),
    (3, "b07103c", True, "本地落后 GitHub,要拉代码"),
    (3, "357316b", True, "既落后 GitHub,线上也没跟上"),
])
def test_should_release_unless_running_build_matches_local(
    behind: int, running: str | None, need: bool, why: str,
) -> None:
    import release

    decision = release.plan_release(behind=behind, running_commit=running, head=HEAD)
    assert decision.needed is need, why


def test_should_distinguish_why_release_is_needed() -> None:
    """「需要发版」的三种原因要分开报:拉代码、只需重启生效、线上版本未知。"""
    import release

    assert release.plan_release(behind=0, running_commit="357316b", head=HEAD).reason == release.REASON_NOT_LIVE
    assert release.plan_release(behind=3, running_commit="b07103c", head=HEAD).reason == release.REASON_BEHIND
    assert release.plan_release(behind=0, running_commit=None, head=HEAD).reason == release.REASON_UNKNOWN_BUILD


def test_should_compare_only_the_short_prefix_of_the_running_commit() -> None:
    """/api/build 给短号(7 位);本地 HEAD 是 40 位,按前缀比,避免长度不同永远判不等。"""
    import release

    assert release.running_matches_head("b07103c", HEAD)
    assert release.running_matches_head("b07103c0" + "0" * 32, HEAD)
    assert not release.running_matches_head("357316b", HEAD)
    assert not release.running_matches_head("", HEAD)
    assert not release.running_matches_head(None, HEAD)


# ---- verify:发版后核验 ----
JOURNAL = "\n".join([
    "\x1b[32m✓\x1b[0m 上线确认:build abc1234 == abc1234,health OK",
    "\x1b[32m✓\x1b[0m 网关一体化确认:external state=running(http://127.0.0.1:4000)",
    "\x1b[1m== ⑧ 功能自检(OSS 依赖 / 内置插件 / 平台命令 / 体检;只报告不拦截)\x1b[0m",
    "\x1b[32m✓\x1b[0m 内置插件包 platform",
    "\x1b[33m⚠\x1b[0m 体检 微信通道:状态 idle",
])


def test_should_parse_release_journal_when_release_succeeded() -> None:
    import verify

    verdict = verify.parse_release_journal(JOURNAL, "abc1234")
    assert verdict.confirmed and verdict.gateway_ok
    assert verdict.smoke_warnings == ["体检 微信通道:状态 idle"]


def test_should_not_confirm_when_build_differs_from_target() -> None:
    import verify

    assert not verify.parse_release_journal(JOURNAL, "fff0000").confirmed


def test_should_rely_on_markers_that_update_script_prints() -> None:
    """verify 解析 update.py 的输出:关键字在 update.py 里改了而 verify 没同步,这里红。"""
    import verify

    source = (DEPLOY / "update.py").read_text(encoding="utf-8")
    for marker in (verify.RELEASE_MARKER, verify.GATEWAY_MARKER, verify.SMOKE_MARKER):
        assert marker in source, marker


def test_should_checkout_target_instead_of_pull_when_rolling_back() -> None:
    import release

    lines = [line.strip() for line in release.build_release_script(60, rollback_to="12b6304").splitlines()]
    assert "git checkout --detach 12b6304" in lines
    assert "git pull --ff-only" not in lines
    assert lines.index("git checkout --detach 12b6304") < lines.index("python3 deploy/update.py --skip-pull")


@pytest.mark.parametrize("target", ["12b6304; rm -rf /", "main", "$(id)", "12b6"])
def test_should_reject_unsafe_rollback_target(target: str) -> None:
    """回滚目标会写进临时任务脚本:只收 7-40 位十六进制提交号,杜绝命令注入。"""
    import release

    with pytest.raises(ValueError):
        release.build_release_script(60, rollback_to=target)
