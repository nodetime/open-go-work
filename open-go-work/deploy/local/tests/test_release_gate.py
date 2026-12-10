"""deploy/update.py 发版门禁:内置插件清单取自代码单一来源 / 重启前等在途任务排空。"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

DEPLOY = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(DEPLOY))


def _load_update():  # type: ignore[no-untyped-def]
    spec = importlib.util.spec_from_file_location("ogw_update", DEPLOY / "update.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


update = _load_update()


def test_should_read_platform_packs_from_runner_source_when_smoke_checking() -> None:
    """清单只在 claude_runner.PLATFORM_PACKS 维护一处:能解析出来,且每个包与其技能都真实存在。

    不写死包名——包怎么拆合(2026-12-07 三包合并为 platform)是代码的事,这里只守住
    「发版自检读到的清单不为空、不指向不存在的目录」。
    """
    packs = update.platform_packs()
    assert packs, "未能从 claude_runner.py 解析出 PLATFORM_PACKS"
    for name in packs:
        root = update.SERVER / "packs" / name
        assert (root / ".claude-plugin" / "plugin.json").is_file(), name
        skills = [p for p in (root / "skills").glob("*") if p.is_dir()]
        assert skills and all((p / "SKILL.md").is_file() for p in skills), name


def test_should_not_abort_release_when_node_bundle_build_fails(monkeypatch) -> None:
    """节点运行包只服务一键接入:构建失败只告警,不能拦住发版。"""
    import subprocess

    def boom(*args, **kwargs):  # type: ignore[no-untyped-def]
        raise subprocess.CalledProcessError(1, "node_bundle")

    # 不能经 update.run:它失败时 sys.exit,会把发版整个终止
    monkeypatch.setattr(update.subprocess, "run", boom)
    warnings: list[str] = []
    monkeypatch.setattr(update, "warn", warnings.append)
    update.node_bundle()
    assert warnings, "构建失败应当告警"


def test_should_return_true_when_lanes_become_idle(monkeypatch) -> None:
    answers = iter([{"busy": True, "running": [{"running": True}]}, {"busy": False, "running": []}])
    monkeypatch.setattr(update, "http_json", lambda *a, **k: next(answers))
    monkeypatch.setattr(update.time, "sleep", lambda s: None)
    assert update.wait_idle(timeout_sec=60, poll_sec=1) is True


def test_should_treat_unreachable_service_as_idle_when_waiting(monkeypatch) -> None:
    monkeypatch.setattr(update, "http_json", lambda *a, **k: None)
    assert update.wait_idle(timeout_sec=60, poll_sec=1) is True


def test_should_give_up_when_still_busy_after_timeout(monkeypatch) -> None:
    monkeypatch.setattr(update, "http_json",
                        lambda *a, **k: {"busy": True, "running": [{"running": True}]})
    clock = iter(range(0, 10_000, 30))
    monkeypatch.setattr(update.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(update.time, "sleep", lambda s: None)
    assert update.wait_idle(timeout_sec=60, poll_sec=1) is False
