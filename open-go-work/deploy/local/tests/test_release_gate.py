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
    """清单只在 claude_runner.PLATFORM_PACKS 维护一处;发版自检按它逐个核对。"""
    assert update.platform_packs() == ("oss-share", "one-take", "zhihu-read")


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
