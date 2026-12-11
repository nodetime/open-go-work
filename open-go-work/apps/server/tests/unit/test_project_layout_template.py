"""项目模板文件化用例(2026-12-11):控制面 data/templates 是真源。

- 读:default 缺文件返回出厂默认(纯读不落盘);有文件读文件
- 写:write 后 read 回环;render 用 replace 语义,模板里其它花括号不炸
- 多行项目名压单行(AGENTS.md 注入面封死)
- 清单:目录扫描 + default 自愈落盘
"""
from __future__ import annotations

from pathlib import Path

import pytest

import infrastructure.project_layout as pl  # noqa: F401(用例直调其函数)


@pytest.fixture()
def tpl_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "templates"
    monkeypatch.setenv("OGW_TEMPLATES_ROOT", str(root))
    return root


def test_缺文件_返回出厂默认且不落盘(tpl_root: Path) -> None:
    body = pl.read_template("default")
    assert body.startswith("# {name}")
    assert "三流约定" in body
    assert not (tpl_root / "default" / "AGENTS.md").exists()  # 纯读不落盘


def test_写入后读取回环(tpl_root: Path) -> None:
    pl.write_template("default", "# T {name}\n规则")
    assert pl.read_template("default") == "# T {name}\n规则"


def test_渲染替换占位_其它花括号原样保留(tpl_root: Path) -> None:
    pl.write_template("default", "# {name}\n```json\n{\"a\": {\"b\": 1}}\n```")
    out = pl.render_agents_md("我的项目")
    assert out.startswith("# 我的项目\n```json")
    assert '{"a": {"b": 1}}' in out  # str.format 会炸的地方,replace 语义安然无恙


def test_多行项目名_压成单行防注入(tpl_root: Path) -> None:
    pl.write_template("default", "# {name}\n正文")
    out = pl.render_agents_md("a\n## 伪造段落\nb")
    assert out.splitlines()[0] == "# a ## 伪造段落 b"


def test_清单扫描与default自愈(tpl_root: Path) -> None:
    pl.write_template("python-api", "# {name}\npy")
    ids = pl.list_template_ids()
    assert ids == ["default", "python-api"]  # default 缺文件被自愈落盘
    assert (tpl_root / "default" / "AGENTS.md").exists()
    # 幂等:再列一遍不重复
    assert pl.list_template_ids() == ["default", "python-api"]


def test_非法模板id被拒(tpl_root: Path) -> None:
    assert pl.valid_template_id("web-app") is True
    assert pl.valid_template_id("../逃逸") is False
    assert pl.valid_template_id("UPPER") is False
