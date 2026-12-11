"""模板 API 用例(2026-12-11 文件化):清单/保存/项目刷新。

复用 test_projects_delete 的 app 装配;模板目录 monkeypatch 到 tmp_path,
不碰仓库 data/。
"""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_projects_delete import make_env as _make_env
from test_projects_delete import seed

from infrastructure.project_layout import ProjectAssetManager


def make_env(tmp_path: Path):
    """删除测试的装配 + 模板能力口(路由三端点走 app.state.project_assets)。"""
    a, *rest = _make_env(tmp_path)
    a.state.project_assets = ProjectAssetManager(tmp_path / "uploads")
    return (a, *rest)


@pytest.fixture()
def tpl_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "templates"
    monkeypatch.setenv("OGW_TEMPLATES_ROOT", str(root))
    return root


def test_模板清单与保存回环(tmp_path: Path, tpl_root: Path):
    a, *_ = make_env(tmp_path)
    with TestClient(a, headers={"x-admin-key": "k"}) as client:
        r = client.get("/api/project-templates")
        assert r.status_code == 200, r.text
        ids = [t["id"] for t in r.json()["templates"]]
        assert ids == ["default"]  # 首次自愈落盘
        r = client.put("/api/project-templates/default", json={"body": "# 新 {name}\nv2"})
        assert r.status_code == 200
        assert r.json()["has_placeholder"] is True
        assert "某项目" in r.json()["preview"]  # 预览已替换占位符
        # 保存后清单反映新正文
        body = next(t["body"] for t in client.get("/api/project-templates").json()["templates"])
        assert body == "# 新 {name}\nv2"


def test_保存空正文422(tmp_path: Path, tpl_root: Path):
    a, *_ = make_env(tmp_path)
    with TestClient(a, headers={"x-admin-key": "k"}) as client:
        assert client.put("/api/project-templates/default", json={"body": "  "}).status_code == 422
        # 路径穿越被 starlette 归一化挡在路由外(404);id 白名单另由单测覆盖
        assert client.put("/api/project-templates/../x", json={"body": "y"}).status_code == 404


def test_本地项目刷新_覆盖AGENTS并补齐三流(tmp_path: Path, tpl_root: Path):
    a, eng, projects, work, _runner = make_env(tmp_path)
    _d, p2 = seed(eng, projects, work)
    # 手动放一个"被改过"的 AGENTS.md:刷新后必须被模板覆盖
    (work / "p2" / "AGENTS.md").write_text("# 用户改过的旧内容", encoding="utf-8")
    with TestClient(a, headers={"x-admin-key": "k"}) as client:
        r = client.post(f"/api/projects/{p2.id}/reseed-template")
        assert r.status_code == 200, r.text
        assert r.json()["agent_md"] == "overwritten"
    text = (work / "p2" / "AGENTS.md").read_text(encoding="utf-8")
    assert text.startswith(f"# {p2.name}")
    assert "用户改过的旧内容" not in text
    for d in ("uploads", "deliver", "tmp", "repos"):
        assert (work / "p2" / d).is_dir()


def test_刷新不存在的模板404(tmp_path: Path, tpl_root: Path):
    a, eng, projects, work, _runner = make_env(tmp_path)
    _d, p2 = seed(eng, projects, work)
    with TestClient(a, headers={"x-admin-key": "k"}) as client:
        assert client.post(
            f"/api/projects/{p2.id}/reseed-template?template_id=ghost"
        ).status_code == 404
