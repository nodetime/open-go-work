"""项目级 CC 设置口:plansDirectory 读/写(项目 cwd/.claude/settings.json)。

写合并已有字段不覆盖;校验:相对路径且不含 ..(不越项目根);空串=清除
(回退全局默认)。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routes import router
from config import Settings
from infrastructure.project_prefs import read_plan_dir, write_plan_dir


def test_写入与回读_项目级settings():
    from tempfile import TemporaryDirectory
    with TemporaryDirectory() as d:
        write_plan_dir(d, "docs/plans")
        got = json.loads((Path(d) / ".claude" / "settings.json").read_text())
        assert got["plansDirectory"] == "docs/plans"
        assert read_plan_dir(d) == "docs/plans"


def test_空串清除_回退全局():
    from tempfile import TemporaryDirectory
    with TemporaryDirectory() as d:
        write_plan_dir(d, "docs/plans")
        write_plan_dir(d, "")
        assert read_plan_dir(d) == ""


def test_合并不覆盖其他字段():
    from tempfile import TemporaryDirectory
    with TemporaryDirectory() as d:
        f = Path(d) / ".claude" / "settings.json"
        f.parent.mkdir(parents=True)
        f.write_text(json.dumps({"model": "glm-5.3"}), encoding="utf-8")
        write_plan_dir(d, "tmp/plans")
        got = json.loads(f.read_text())
        assert got["model"] == "glm-5.3" and got["plansDirectory"] == "tmp/plans"


@pytest.mark.parametrize("bad", ["/abs/plans", "../escape", "a/../../b", "~/plans"])
def test_非法路径拒绝(bad):
    from tempfile import TemporaryDirectory
    with TemporaryDirectory() as d, pytest.raises(ValueError):
        write_plan_dir(d, bad)


def test_首尾空白被strip后接受():
    from tempfile import TemporaryDirectory
    with TemporaryDirectory() as d:
        write_plan_dir(d, "  docs/plans  ")
        assert read_plan_dir(d) == "docs/plans"


def test_api_项目计划目录_读写():
    from tempfile import TemporaryDirectory
    with TemporaryDirectory() as d:
        app = FastAPI()
        app.include_router(router)
        app.state.settings = Settings(_env_file=None, admin_key="k")
        app.state.read_plan_dir = read_plan_dir
        app.state.write_plan_dir = write_plan_dir
        app.state.plan_dir_default = ".claude/plans"

        class P:
            id, name, cwd = 1, "t", d
        app.state.projects = type("S", (), {
            "list_all": staticmethod(lambda: [P]),
            "get": staticmethod(lambda pid: P if pid == P.id else None),
        })()
        c = TestClient(app, headers={"x-admin-key": "k"})
        r = c.put("/api/projects/1/plan-dir", json={"plan_dir": "docs/plans"})
        assert r.status_code == 200
        r = c.get("/api/projects/1/plan-dir")
        assert r.json()["plan_dir"] == "docs/plans"
        assert r.json()["fallback"] == ".claude/plans"  # 全局当前值
        assert c.get("/api/projects/9/plan-dir").status_code == 404
        assert c.put("/api/projects/1/plan-dir",
                     json={"plan_dir": "../x"}).status_code == 422


def test_最新计划文件_按mtime取且相对路径():
    import os
    import time
    from tempfile import TemporaryDirectory
    with TemporaryDirectory() as d:
        assert read_plan_dir.__module__  # noqa: B018(引用防误删)
        from infrastructure.project_prefs import latest_plan_file
        assert latest_plan_file(d) is None  # 无目录
        dd = Path(d) / "docs" / "plans"
        dd.mkdir(parents=True)
        old = dd / "old.md"
        old.write_text("old", encoding="utf-8")
        new = dd / "new.md"
        new.write_text("new", encoding="utf-8")
        # 显式拉开 mtime:sleep 制造时间差在满载全量跑时会撞同一 mtime 粒度(偶发红)
        stamp = time.time()
        os.utime(old, (stamp - 60, stamp - 60))
        os.utime(new, (stamp, stamp))
        # 项目级 plansDirectory 指到 docs/plans 才会被扫到
        write_plan_dir(d, "docs/plans")
        assert latest_plan_file(d) == "docs/plans/new.md"
