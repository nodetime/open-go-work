"""files API 用例:项目工作区文件管理——浏览/读/编辑保存/上传/删除/建目录。

真 SafeFileBrowser + 临时项目目录;越界一律 404(不泄露存在性)。
"""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routes import router
from config import Settings
from infrastructure.files import SafeFileBrowser
from infrastructure.repositories import SqliteProjectStore


@pytest.fixture()
def env(tmp_path: Path):
    from infrastructure.db import make_engine

    store = SqliteProjectStore(
        make_engine(f"sqlite:///{tmp_path}/t.db"), work_root=tmp_path / "work"
    )
    project = store.create("wxid_t", "demo")
    sample = tmp_path / "work" / f"p{project.id}"  # create 已建工作区
    (sample / "hello.txt").write_text("你好", encoding="utf-8")
    (sample / "sub").mkdir()
    (sample / "sub" / "n.md").write_text("# n", encoding="utf-8")
    app = FastAPI()
    app.include_router(router)
    app.state.settings = Settings(_env_file=None, admin_key="k")
    app.state.projects = store
    app.state.make_browser = SafeFileBrowser
    client = TestClient(app, headers={"x-admin-key": "k"})
    return client, project, sample


def test_列表与读文本(env):
    client, project, _sample = env
    rows = client.get(f"/api/projects/{project.id}/files").json()
    names = [r["name"] for r in rows]
    # 建项目即播种三流(ADR-002):目录里必有 uploads/deliver/tmp/repos + AGENTS.md;
    # .claude 放开显示(项目级 hooks 用户要能核对,ADR-003)
    assert set(names) == {
        "sub", "hello.txt", "uploads", "deliver", "tmp", "repos",
        "AGENTS.md", ".claude"}
    assert names.index("sub") < names.index("hello.txt")  # 目录在前
    body = client.get(f"/api/projects/{project.id}/file", params={"path": "hello.txt"}).json()
    assert body["encoding"] == "text" and body["content"] == "你好"


def test_编辑保存读回_自动建父目录(env):
    client, project, sample = env
    r = client.put(f"/api/projects/{project.id}/file",
                   json={"path": "docs/new.txt", "content": "改过"})
    assert r.status_code == 200
    assert (sample / "docs" / "new.txt").read_text(encoding="utf-8") == "改过"
    assert client.get(f"/api/projects/{project.id}/file",
                      params={"path": "docs/new.txt"}).json()["content"] == "改过"


def test_上传固定顶级uploads_时间戳前缀命名(env):
    """项目级决策:一切上传落 uploads/ 一级目录,yyyymmddhhmmss_原名,
    path 参数失效(兼容旧调用方);同名连发不覆盖。"""
    client, project, sample = env
    r1 = client.post(f"/api/projects/{project.id}/upload",
                     data={"path": "sub"},  # 旧参数:应被忽略
                     files={"file": ("图.png", b"\x89PNG fake", "image/png")})
    assert r1.status_code == 200
    p1 = r1.json()["path"]
    assert p1.startswith("uploads/") and p1.endswith("_图.png")
    assert len(p1.split("/")[1].split("_")[0]) == 14  # 时间戳到秒
    assert (sample / p1).read_bytes() == b"\x89PNG fake"
    # 同名再传:时间戳不同 → 新文件,不覆盖
    r2 = client.post(f"/api/projects/{project.id}/upload",
                     files={"file": ("图.png", b"\x89PNG fake2", "image/png")})
    p2 = r2.json()["path"]
    assert p2 != p1 and (sample / p2).read_bytes() == b"\x89PNG fake2"


def test_mkdir与删除_目录递归(env):
    client, project, sample = env
    assert client.post(f"/api/projects/{project.id}/mkdir",
                       json={"path": "a/b"}).status_code == 200
    assert (sample / "a" / "b").is_dir()
    assert client.delete(f"/api/projects/{project.id}/entry",
                         params={"path": "sub"}).status_code == 200
    assert not (sample / "sub").exists()  # 递归删干净


def test_越界与不存在一律404(env):
    client, project, _sample = env
    for method, url, kw in [
        ("get", f"/api/projects/{project.id}/files", {"params": {"path": "../"}}),
        ("get", f"/api/projects/{project.id}/file", {"params": {"path": "../xx"}}),
        ("put", f"/api/projects/{project.id}/file", {"json": {"path": "../w.txt", "content": "x"}}),
        ("delete", f"/api/projects/{project.id}/entry", {"params": {"path": ".."}}),
        ("get", f"/api/projects/{project.id}/file", {"params": {"path": "nope.txt"}}),
    ]:
        assert getattr(client, method)(url, **kw).status_code == 404
    assert client.get("/api/projects/999/files").status_code == 404


def test_asset预览三态_本地命中_白名单外404(tmp_path, monkeypatch):
    """ADR-009:本地文件直回;白名单外(任意路径)404 防任意读。"""

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from api.routes import router
    from config import Settings
    from infrastructure.db import make_engine
    from infrastructure.repositories import SqliteProjectStore

    engine = make_engine(f"sqlite:///{tmp_path}/t.db")
    projects = SqliteProjectStore(engine, work_root=tmp_path / "work")
    projects.create("wxid_t", "demo")
    img = tmp_path / "work" / "p1" / "uploads" / "a.png"
    img.parent.mkdir(parents=True, exist_ok=True)
    img.write_bytes(b"\x89PNG fake")
    app = FastAPI()
    app.include_router(router)
    app.state.settings = Settings(_env_file=None, admin_key="k")
    app.state.projects = projects
    client = TestClient(app, headers={"x-admin-key": "k"})
    r = client.get("/api/asset", params={"path": str(img)})
    assert r.status_code == 200 and r.content.startswith(b"\x89PNG")  # 态①本地
    evil = tmp_path / "etc_passwd"
    evil.write_text("x")
    assert client.get("/api/asset", params={"path": str(evil)}).status_code == 404
    assert client.get("/api/asset", params={
        "path": str(img) + ".miss.png"}).status_code == 404  # 双无(无 mirror)


def test_asset_derive_key_派生与白名单同源(tmp_path):
    from infrastructure.attachment_mirror import AttachmentMirror

    derive_key = AttachmentMirror.derive_key

    root = tmp_path / "work" / "p1"
    f = root / "uploads" / "x.png"
    assert derive_key(f, root=root, tag="p1") == "attach/p1/uploads/x.png"
    assert derive_key(tmp_path / "elsewhere", root=root, tag="p1") is None


# ------------------------------------------------------------ 搜索(2026-12-06)


def test_文件名搜索与全文搜索(env):
    """双链路:file-search 打字即走(零 IO);file-grep 显式触发带行号。"""
    client, project, sample = env
    (sample / "src").mkdir()
    (sample / "src" / "app.py").write_text("a\nTODO fix\n", encoding="utf-8")
    r = client.get(f"/api/projects/{project.id}/file-search", params={"q": "app"})
    assert r.status_code == 200
    body = r.json()
    assert body["truncated"] is False and body["partial"] is False
    assert "src/app.py" in [i["path"] for i in body["items"]]
    hit = next(i for i in body["items"] if i["path"] == "src/app.py")
    assert hit["is_dir"] is False
    r2 = client.get(f"/api/projects/{project.id}/file-grep", params={"q": "TODO"})
    assert r2.status_code == 200
    hits = r2.json()["hits"]
    assert {"path": "src/app.py", "line": 2, "text": "TODO fix"} in hits


def test_搜索鉴权与短查询(env):
    client, project, _sample = env
    nokey = TestClient(client.app)  # 无鉴权头
    search = f"/api/projects/{project.id}/file-search"
    assert nokey.get(search, params={"q": "x"}).status_code == 401
    assert client.get("/api/projects/999/file-search", params={"q": "x"}).status_code == 404
    grep = f"/api/projects/{project.id}/file-grep"
    assert client.get(grep, params={"q": "x"}).json()["hits"] == []
    empty = client.get(f"/api/projects/{project.id}/file-search", params={"q": ""}).json()
    assert empty["items"] == [] and empty["partial"] is False
