"""插件详情用例:pack 目录读取——manifest + 技能/指令/专家三分结构。

CC 插件规范:pack 根下 .claude-plugin/plugin.json(manifest)、
skills/<s>/SKILL.md(frontmatter: name/description + 正文)、
commands/*.md、agents/*.md(frontmatter 兼容)。名字越界一律拒绝。
"""
from __future__ import annotations

from pathlib import Path

import pytest

from infrastructure.packs import read_pack_detail


@pytest.fixture()
def root(tmp_path: Path) -> Path:
    pk = tmp_path / "packs"
    (pk / "demo" / ".claude-plugin").mkdir(parents=True)
    (pk / "demo" / ".claude-plugin" / "plugin.json").write_text(
        '{"name": "demo", "description": "演示插件", "version": "1.2.0"}',
        encoding="utf-8")
    (pk / "demo" / "skills" / "crawl").mkdir(parents=True)
    (pk / "demo" / "skills" / "crawl" / "SKILL.md").write_text(
        "---\nname: crawl\ndescription: 网页抓取技能\n---\n\n# 抓取\n按步骤来",
        encoding="utf-8")
    (pk / "demo" / "skills" / "write").mkdir(parents=True)
    (pk / "demo" / "skills" / "write" / "SKILL.md").write_text(
        "---\nname: write\ndescription: 写作技能\n---\n\n正文", encoding="utf-8")
    (pk / "demo" / "commands").mkdir()
    (pk / "demo" / "commands" / "gen.md").write_text(
        "---\ndescription: 生成日报\n---\n命令体", encoding="utf-8")
    (pk / "demo" / "agents").mkdir()
    (pk / "demo" / "agents" / "coder.md").write_text(
        "---\ndescription: 编码专家\n---\n专家设定", encoding="utf-8")
    return pk


def test_读取三分结构(root):
    d = read_pack_detail(root, "demo")
    assert (d.name, d.description, d.version) == ("demo", "演示插件", "1.2.0")
    assert [s.name for s in d.skills] == ["crawl", "write"]
    assert d.skills[0].description == "网页抓取技能"
    assert "按步骤来" in d.skills[0].body
    assert [c.name for c in d.commands] == ["gen"]
    assert d.commands[0].description == "生成日报"
    assert [a.name for a in d.agents] == ["coder"]


def test_缺manifest与空目录容忍(root):
    (root / "bare").mkdir()
    d = read_pack_detail(root, "bare")
    assert d.name == "bare" and d.version == "" and d.skills == []


def test_名字越界与不存在拒绝(root):
    (root / "secret").mkdir()
    for bad in ("../etc", "..%2f", "nope"):
        with pytest.raises(FileNotFoundError):
            read_pack_detail(root, bad)


def test_路由_详情与404(tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from api.routes import router
    from config import Settings

    (tmp_path / "packs" / "demo" / "skills" / "s1").mkdir(parents=True)
    (tmp_path / "packs" / "demo" / "skills" / "s1" / "SKILL.md").write_text(
        "---\nname: s1\ndescription: d\n---\n正文", encoding="utf-8")
    app = FastAPI()
    app.include_router(router)
    app.state.settings = Settings(_env_file=None, admin_key="k")
    app.state.read_pack = lambda name: read_pack_detail(tmp_path / "packs", name)
    client = TestClient(app, headers={"x-admin-key": "k"})
    body = client.get("/api/packs/demo/detail").json()
    assert body["skills"][0]["name"] == "s1" and "正文" in body["skills"][0]["body"]
    assert client.get("/api/packs/nope/detail").status_code == 404


def test_mcp连接器与hooks识别(root):
    (root / "demo" / ".mcp.json").write_text(
        '{"mcpServers": {"web": {"command": "npx", "args": ["-y", "web-search"]},'
        ' "db": {"url": "http://localhost:9 "}}}', encoding="utf-8")
    (root / "demo" / "hooks").mkdir()
    (root / "demo" / "hooks" / "hooks.json").write_text("{}", encoding="utf-8")
    d = read_pack_detail(root, "demo")
    assert [c.name for c in d.connectors] == ["web", "db"]
    assert d.connectors[0].description == "npx -y web-search"
    assert d.has_hooks is True


def test_无mcp无hooks为零态(root):
    d = read_pack_detail(root, "demo")
    assert d.connectors == [] and d.has_hooks is False


def test_插件文件全套_浏览读写删(tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from api.routes import router
    from config import Settings
    from infrastructure.files import SafeFileBrowser

    (tmp_path / "packs" / "demo").mkdir(parents=True)
    (tmp_path / "packs" / "demo" / "SKILL.md").write_text("# hi", encoding="utf-8")
    (tmp_path / "packs" / "demo" / "sub").mkdir()
    app = FastAPI()
    app.include_router(router)
    app.state.settings = Settings(_env_file=None, admin_key="k")
    app.state.pack_browser = lambda name: SafeFileBrowser(tmp_path / "packs" / name)
    client = TestClient(app, headers={"x-admin-key": "k"})

    rows = client.get("/api/packs/demo/files").json()
    assert [r["name"] for r in rows] == ["sub", "SKILL.md"]  # .claude-plugin 等照显
    body = client.get("/api/packs/demo/file", params={"path": "SKILL.md"}).json()
    assert body["content"] == "# hi"
    assert client.put("/api/packs/demo/file",
                      json={"path": "new.md", "content": "写"}).status_code == 200
    assert (tmp_path / "packs" / "demo" / "new.md").read_text(encoding="utf-8") == "写"
    assert client.delete("/api/packs/demo/entry",
                         params={"path": "new.md"}).status_code == 200
    assert not (tmp_path / "packs" / "demo" / "new.md").exists()
    # 越界:插件名带路径分隔一律 404
    assert client.get("/api/packs/..%2Fdemo/files").status_code in (404, 422)


def test_智谱mcp连接器_desc带url与env引用鉴权(root):
    """url 型连接器:desc = url + Authorization;${ENV} 字面量保留(非明文 key)。"""
    (root / "zhipu" / ".claude-plugin").mkdir(parents=True)
    (root / "zhipu" / ".claude-plugin" / "plugin.json").write_text(
        '{"name": "zhipu-mcp", "description": "智谱连接器"}', encoding="utf-8")
    (root / "zhipu" / ".mcp.json").write_text(
        '{"mcpServers": {'
        '"web-search-prime": {"type": "http",'
        ' "url": "https://open.bigmodel.cn/api/mcp/web_search_prime/mcp",'
        ' "headers": {"Authorization": "Bearer ${ZHIPU_API_KEY}"}},'
        '"web-reader": {"type": "http",'
        ' "url": "https://open.bigmodel.cn/api/mcp/web_reader/mcp",'
        ' "headers": {"Authorization": "Bearer ${ZHIPU_API_KEY}"}}}}',
        encoding="utf-8")
    d = read_pack_detail(root, "zhipu")
    assert [c.name for c in d.connectors] == ["web-search-prime", "web-reader"]
    desc = d.connectors[0].description
    assert "open.bigmodel.cn/api/mcp/web_search_prime/mcp" in desc
    assert "Bearer ${ZHIPU_API_KEY}" in desc  # 展开留给 CC,详情不泄明文


def test_路由_项目指令聚合(tmp_path):
    """GET /api/projects/:id/commands:挂载包的指令全名清单(包:名);未挂载不出现。"""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from api.routes import router
    from config import Settings
    from infrastructure.db import make_engine
    from infrastructure.repositories import (
        SqliteProjectStore,
        SqliteSkillPackStore,
    )

    for name, cmds in {"copywriting": ["xhs", "moments"], "zhipu-mcp": ["search"]}.items():
        d = tmp_path / "packs" / name / "commands"
        d.mkdir(parents=True)
        for c in cmds:
            (d / f"{c}.md").write_text(
                f"---\ndescription: {c}的描述\n---\n正文", encoding="utf-8")

    engine = make_engine(f"sqlite:///{tmp_path}/t.db")
    projects = SqliteProjectStore(engine, work_root=tmp_path / "work")
    p = projects.create("wxid_t", "demo")
    packs_store = SqliteSkillPackStore(engine)
    packs_store.upsert_pack("copywriting", "文案")
    packs_store.upsert_pack("zhipu-mcp", "智谱")
    packs_store.grant(p.id, "copywriting", always_on=True)

    app = FastAPI()
    app.include_router(router)
    app.state.settings = Settings(_env_file=None, admin_key="k")
    app.state.projects = projects
    app.state.skill_packs = packs_store
    app.state.read_pack = lambda name: read_pack_detail(tmp_path / "packs", name)
    from infrastructure.packs import read_dir_commands
    app.state.read_dir_commands = read_dir_commands
    client = TestClient(app, headers={"x-admin-key": "k"})

    rows = client.get(f"/api/projects/{p.id}/commands").json()
    cmd_names = [r["name"] for r in rows if r.get("kind", "command") == "command"]
    # 原生精选(静态字典)常驻清单头:全部 stdin 实测可用,零轮次不烧模型
    natives = [r["name"] for r in rows if r.get("kind") == "native"]
    assert natives == ["compact", "clear", "context", "model", "cost"]
    assert all(r["pack"] == "" for r in rows if r.get("kind") == "native")
    assert sorted(cmd_names) == ["copywriting:moments", "copywriting:xhs"]
    by = {r["name"]: r for r in rows}
    assert by["copywriting:xhs"]["description"] == "xhs的描述"
    assert by["copywriting:xhs"]["pack"] == "copywriting"
    assert all(not r["name"].startswith("zhipu") for r in rows)  # 未挂载不出现
    assert client.get("/api/projects/9999/commands").status_code == 404


def test_路由_指令聚合含项目级与包技能(tmp_path):
    """项目工作区 .claude/commands(短名,pack 空)+ 挂载包技能(kind=skill)。"""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from api.routes import router
    from config import Settings
    from infrastructure.db import make_engine
    from infrastructure.repositories import (
        SqliteProjectStore,
        SqliteSkillPackStore,
    )

    work = tmp_path / "work" / "p1"
    (work / ".claude" / "commands").mkdir(parents=True)
    (work / ".claude" / "commands" / "daily.md").write_text(
        "---\ndescription: 项目日报\n---\n正文", encoding="utf-8")
    pk = tmp_path / "packs" / "copywriting"
    (pk / "skills" / "xhs" / ".." / ".." / "commands").mkdir(parents=True, exist_ok=True)
    (pk / "skills" / "xhs").mkdir(parents=True, exist_ok=True)
    (pk / "skills" / "xhs" / "SKILL.md").write_text(
        "---\nname: xhs\ndescription: 小红书标题\n---\n正文", encoding="utf-8")

    engine = make_engine(f"sqlite:///{tmp_path}/t.db")
    projects = SqliteProjectStore(engine, work_root=tmp_path / "work")
    p = projects.create("wxid_t", "demo")
    packs_store = SqliteSkillPackStore(engine)
    packs_store.upsert_pack("copywriting", "文案")
    packs_store.grant(p.id, "copywriting", always_on=True)

    app = FastAPI()
    app.include_router(router)
    app.state.settings = Settings(_env_file=None, admin_key="k")
    app.state.projects = projects
    app.state.skill_packs = packs_store
    app.state.read_pack = lambda name: read_pack_detail(tmp_path / "packs", name)
    from infrastructure.packs import read_dir_commands
    app.state.read_dir_commands = read_dir_commands
    client = TestClient(app, headers={"x-admin-key": "k"})

    rows = client.get(f"/api/projects/{p.id}/commands").json()
    by = {r["name"]: r for r in rows}
    assert by["daily"]["pack"] == "" and by["daily"]["description"] == "项目日报"
    assert by["daily"].get("kind", "command") == "command"
    assert by["xhs"]["pack"] == "copywriting" and by["xhs"]["kind"] == "skill"
