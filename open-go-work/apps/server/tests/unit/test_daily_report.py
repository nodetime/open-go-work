"""daily_report(受控运维脚本)用例:服务重启窗口/探针异常的韧性。

历史上此脚本在 pytest 覆盖之外(send 裸 urlopen 零重试,撞服务
graceful 排干即退出 1,用户实报晨报失败)。网络层全部 mock,不碰真服务。
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from unittest import mock

import pytest

_SPEC = importlib.util.spec_from_file_location(
    "daily_report", Path(__file__).resolve().parents[2] / "scripts" / "daily_report.py")
dr = importlib.util.module_from_spec(_SPEC)
sys.modules["daily_report"] = dr
_SPEC.loader.exec_module(dr)


def test_collect服务不可达_降级报告不炸():
    with mock.patch("urllib.request.urlopen", side_effect=OSError("refused")):
        text = dr.collect()
    assert "状态获取失败" in text


def test_collect探针异常_占位不打断():
    with mock.patch.object(dr, "_sh", side_effect=RuntimeError("boom")), \
         mock.patch("urllib.request.urlopen") as ur:
        ur.return_value.__enter__.return_value.read.return_value = b"{}"
        text = dr.collect()
    assert "☀️" in text  # 报告照常成型


def test_send首败重试成功_吞掉重启窗口():
    calls = []
    ok = mock.MagicMock()
    ok.__enter__.return_value.read.return_value = b'{"ok": true}'

    def flaky(req, timeout=0):
        calls.append(1)
        if len(calls) == 1:
            raise OSError("connection refused")  # 撞 graceful 排干
        return ok

    with mock.patch.object(dr, "_env", lambda key: "test-key"), \
         mock.patch("urllib.request.urlopen", side_effect=flaky), \
         mock.patch("time.sleep") as sleep:
        dr.send("测试晨报")
    assert len(calls) == 2  # 第二次成功
    sleep.assert_called()  # 重试间隔生效


def test_send全败_上抛退出告警语义():
    with mock.patch.object(dr, "_env", lambda key: "test-key"), \
         mock.patch("urllib.request.urlopen", side_effect=OSError("down")), \
         mock.patch("time.sleep"), pytest.raises(RuntimeError, match="三次重试均失败"):
        dr.send("测试晨报")
