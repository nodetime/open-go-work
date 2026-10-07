"""git 路由全链路:TestClient + 本地裸仓当远端(不碰网)。

import→status→diff→commit→discard→push 一条龙;导入失败回滚 purge。
"""
import asyncio
import subprocess
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routes import router
from config import Settings
from infrastructure.db import make_engine
from infrastructure.gitops import GitOps
from infrastructure.repositories import SqliteProjectStore


def _sh(*args: str, cwd: str | None = None) -> None:
    subprocess.run(args, cwd=cwd, check=True, capture_output=True)


@pytest.fixture()
def client(tmp_path: Path):
    origin = tmp_path / "origin.git"
    seed = tmp_path / "seed"
    seed.mkdir()
    (seed / "hello.txt").write_text("v1\n", encoding="utf-8")
    _sh("git", "init", "-b", "main", str(seed))
    _sh("git", "add", "-A", cwd=str(seed))
    _sh("git", "-C", str(seed), "-c", "user.name=t", "-c", "user.email=t@t",
        "commit", "-m", "init")
    _sh("git", "clone", "--bare", str(seed), str(origin))

    from infrastructure.gitops import GitError, repo_name_of
    app = FastAPI()
    app.include_router(router)
    app.state.settings = Settings(_env_file=None, admin_key="k")
    app.state.projects = SqliteProjectStore(
        make_engine(f"sqlite:///{tmp_path}/t.db"), work_root=tmp_path / "work"
    )
    from infrastructure.repositories import SqliteSessionStore, SqliteSkillPackStore
    app.state.sessions = SqliteSessionStore(
        make_engine(f"sqlite:///{tmp_path}/s.db"))  # projects 列表组装要 has_session
    app.state.skill_packs = SqliteSkillPackStore(
        make_engine(f"sqlite:///{tmp_path}/p.db"))  # …与 pack_count
    app.state.gitops = GitOps()
    app.state.git_error = GitError
    app.state.repo_name = repo_name_of
    return TestClient(app, headers={"x-admin-key": "k"}), f"file://{origin}"


def test_导入到推送一条龙(client):
    c, url = client
    r = c.post("/api/projects/import", json={"url": url})
    assert r.status_code == 200, r.text
    pid = r.json()["project"]["id"]
    assert r.json()["project"]["branch"] == "main"

    # status:三流播种未跟踪
    st = c.get(f"/api/projects/{pid}/git/status").json()
    assert st["is_repo"] and st["branch"] == "main"
    assert {"mark": "?", "path": "AGENTS.md"} in st["entries"]

    # 改文件 → diff → commit(smart 全量)
    work = Path(_cwd_of(c, pid))
    (work / "hello.txt").write_text("v2\n", encoding="utf-8")
    d = c.get(f"/api/projects/{pid}/git/diff", params={"path": "hello.txt"}).json()["diff"]
    assert "-v1" in d and "+v2" in d

    r = c.post(f"/api/projects/{pid}/git/commit", json={"message": "升 v2"})
    assert r.status_code == 200 and "升 v2" in r.json()["summary"]
    st = c.get(f"/api/projects/{pid}/git/status").json()
    assert st["ahead"] == 1 and not [
        e for e in st["entries"] if e["path"] == "hello.txt"]

    # push 后 ahead 归零
    r = c.post(f"/api/projects/{pid}/git/sync", json={"op": "push"})
    assert r.status_code == 200
    assert c.get(f"/api/projects/{pid}/git/status").json()["ahead"] == 0

    # discard:新改动一撤就没
    (work / "hello.txt").write_text("误改\n", encoding="utf-8")
    (work / "垃圾.txt").write_text("x", encoding="utf-8")
    r = c.post(f"/api/projects/{pid}/git/discard",
               json={"paths": ["hello.txt", "垃圾.txt"]})
    assert r.status_code == 200
    st = c.get(f"/api/projects/{pid}/git/status").json()
    assert not [e for e in st["entries"] if e["path"] in ("hello.txt", "垃圾.txt")]
    assert (work / "hello.txt").read_text(encoding="utf-8") == "v2\n"
    assert not (work / "垃圾.txt").exists()


def _cwd_of(c, pid):
    projects = c.get("/api/projects").json()
    return next(p.get("cwd") for p in projects if p["id"] == pid)


def test_导入失败回滚不留壳(client):
    c, _ = client
    r = c.post("/api/projects/import", json={"url": "file:///nonexistent/repo.git"})
    assert r.status_code == 502 and "导入失败" in r.json()["detail"]
    names = [p["name"] for p in c.get("/api/projects").json()]
    assert "repo" not in names  # 半截壳已 purge


def test_空message与非法op(client):
    c, url = client
    pid = c.post("/api/projects/import", json={"url": url}).json()["project"]["id"]
    assert c.post(f"/api/projects/{pid}/git/commit",
                  json={"message": " "}).status_code == 400
    assert c.post(f"/api/projects/{pid}/git/sync",
                  json={"op": "rebase"}).status_code == 502


def test_非仓库项目status不炸(client, tmp_path):
    c, _ = client
    r = c.post("/api/projects?sender=wxid_t&name=普通项目")
    assert r.status_code == 200
    pid = r.json()["project"]["id"]
    st = c.get(f"/api/projects/{pid}/git/status").json()
    assert st["is_repo"] is False and st["entries"] == []


def test_嵌套项目status如实相告(client, tmp_path):
    """目录嵌在外层仓库(忽略区):is_repo=False + nested_root 指外层根,
    前端换文案解释,不显示空列表装没事。"""
    c, _ = client
    # 外层仓库 = work_root 本身:之后建的项目目录必然嵌在里面
    outer = tmp_path / "work"
    _sh("git", "init", "-b", "main", str(outer))
    projects = c.app.state.projects
    p = projects.create("wxid_t", "嵌套仔")
    st = c.get(f"/api/projects/{p.id}/git/status").json()
    assert st["is_repo"] is False
    assert st["nested_root"].endswith("work")
