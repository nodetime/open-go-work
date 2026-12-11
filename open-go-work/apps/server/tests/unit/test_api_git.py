"""git 路由全链路:TestClient + 本地裸仓当远端(不碰网)。

import→status→diff→commit→discard→push 一条龙;导入失败回滚 purge。
"""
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
    r = c.post("/api/projects?sender=wxid_t&name=普通项目&slug=tb49d0236")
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


def _mk_repo(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    _sh("git", "init", "-b", "main", str(path))


def test_仓库发现_普通项目只列repos直属工作树(client):
    """repos/ 直属的工作树在列;裸仓库与更深层嵌套不进列表。"""
    c, _ = client
    pid = c.post("/api/projects?sender=wxid_t&name=多仓项目&slug=ta103f1ad").json()["project"]["id"]
    repos = Path(_cwd_of(c, pid)) / "repos"
    _mk_repo(repos / "demo-app")
    _sh("git", "init", "--bare", str(repos / "origin.git"))  # e2e 远端,不给人操作
    _mk_repo(repos / "deep" / "inner")  # 深层:非直属,不扫
    r = c.get(f"/api/projects/{pid}/git/repos")
    assert r.status_code == 200, r.text
    assert [x["path"] for x in r.json()["repos"]] == ["repos/demo-app"]
    assert r.json()["repos"][0]["name"] == "demo-app"


def test_仓库发现_项目根本身是仓库时含根(client):
    """导入型项目(项目即仓库):列表第一项是项目根(path 空串)。"""
    c, url = client
    pid = c.post("/api/projects/import", json={"url": url}).json()["project"]["id"]
    r = c.get(f"/api/projects/{pid}/git/repos")
    assert r.status_code == 200, r.text
    assert [x["path"] for x in r.json()["repos"]] == [""]  # 三流播种无 repos 子仓库


def test_子仓库全链路_repo参数(client):
    """普通项目的 repos/ 子仓库:status→commit 全走 repo 参数;
    不传 repo 时项目根的原判定不受影响。"""
    c, _ = client
    pid = c.post("/api/projects?sender=wxid_t&name=子仓项目&slug=t1e82a740").json()["project"]["id"]
    sub = Path(_cwd_of(c, pid)) / "repos" / "demo-app"
    _mk_repo(sub)
    (sub / "a.txt").write_text("v1\n", encoding="utf-8")
    q = {"repo": "repos/demo-app"}
    st = c.get(f"/api/projects/{pid}/git/status", params=q).json()
    assert st["is_repo"] and st["branch"] == "main"
    assert {"mark": "?", "path": "a.txt"} in st["entries"]
    d = c.get(f"/api/projects/{pid}/git/diff", params={**q, "path": "a.txt"}).json()["diff"]
    assert d == ""  # 未跟踪文件不在 diff HEAD 里
    r = c.post(f"/api/projects/{pid}/git/commit",
               json={"message": "init", "paths": ["a.txt"]}, params=q)
    assert r.status_code == 200, r.text
    st = c.get(f"/api/projects/{pid}/git/status", params=q).json()
    assert not [e for e in st["entries"] if e["path"] == "a.txt"]
    # 项目根本身依旧非仓库(缺省 repo = 原行为)
    assert c.get(f"/api/projects/{pid}/git/status").json()["is_repo"] is False


def test_repo路径穿越与不存在均被拒(client):
    c, _ = client
    pid = c.post("/api/projects?sender=wxid_t&name=穿越仔&slug=t61b17916").json()["project"]["id"]
    assert c.get(f"/api/projects/{pid}/git/status",
                 params={"repo": "../evil"}).status_code == 400
    assert c.get(f"/api/projects/{pid}/git/status",
                 params={"repo": "repos/没有"}).status_code == 404


def test_仓库发现_忽略区目录不冒充仓库(client):
    """rev-parse 会爬到外层大仓:忽略区里的普通目录(项目根或 repos/ 子目录)
    返回 true 但不是仓库根——清单不得出现点开只给嵌套提示的假选项。"""
    c, _ = client
    pid = c.post("/api/projects?sender=wxid_t&name=探子&slug=t7cb96901").json()["project"]["id"]
    outer = Path(_cwd_of(c, pid)).parent
    _sh("git", "init", "-b", "main", str(outer))  # work_root 本身成外层大仓
    pid = c.post("/api/projects?sender=wxid_t&name=忽略区仔&slug=tf8b56c86").json()["project"]["id"]
    plain = Path(_cwd_of(c, pid)) / "repos" / "plain"
    plain.mkdir(parents=True)
    (plain / "x.txt").write_text("x", encoding="utf-8")
    r = c.get(f"/api/projects/{pid}/git/repos")
    assert r.status_code == 200, r.text
    assert r.json()["repos"] == []  # 项目根与 repos/plain 都是外层忽略区目录


def test_导入仓库名撞上已有英文名时不炸且项目有可用英文名(client):
    """仓库名恰好是别的项目的 slug:导入不能 500,也不能留半截壳;新项目退回 p-{id} 占位英文名。"""
    from infrastructure.gitops import repo_name_of

    c, url = client
    taken = repo_name_of(url).lower()
    assert c.post(f"/api/projects?sender=wxid_t&name=占位&slug={taken}").status_code == 200
    r = c.post("/api/projects/import", json={"url": url})
    assert r.status_code == 200, r.text
    assert r.json()["project"]["slug"].startswith("p-")
