"""./ogw 接管保护:线上那种由别的方式配好的机器,首次 setup 在写任何文件之前就拒绝。"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import ogw

PROD_LIKE_ENV = "OGW_ADMIN_KEY=abc123\nOGW_GATEWAY_URL=http://127.0.0.1:4000\nOGW_GATEWAY_KEY=sk-prod\n"


@pytest.fixture()
def prod_like(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    state = tmp_path / ".state"
    app_env = tmp_path / ".env"
    app_env.write_text(PROD_LIKE_ENV, encoding="utf-8")
    monkeypatch.setattr(ogw, "STATE", state)
    monkeypatch.setattr(ogw, "SECRETS_FILE", state / "secrets.env")
    monkeypatch.setattr(ogw, "APP_ENV", app_env)
    return tmp_path


def _args(adopt: bool) -> argparse.Namespace:
    return argparse.Namespace(adopt=adopt, supervisor="auto", rebuild=False)


def test_should_refuse_before_writing_anything_when_machine_configured_elsewhere(prod_like: Path) -> None:
    with pytest.raises(SystemExit):
        ogw.cmd_setup(_args(adopt=False))
    assert not (prod_like / ".state").exists()  # 密钥文件一个都没写
    assert (prod_like / ".env").read_text(encoding="utf-8") == PROD_LIKE_ENV  # .env 原样


def test_should_allow_takeover_when_adopt_flag_given(prod_like: Path) -> None:
    ogw._guard_foreign_machine(_args(adopt=True))  # 不抛即放行


def test_should_allow_when_machine_already_managed_by_ogw(prod_like: Path) -> None:
    (prod_like / ".state").mkdir()
    (prod_like / ".state" / "secrets.env").write_text("OGW_ADMIN_KEY=x\n", encoding="utf-8")
    ogw._guard_foreign_machine(_args(adopt=False))
