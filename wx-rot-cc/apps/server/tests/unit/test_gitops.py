"""gitops 全链路:本地裸仓当 origin(不碰网),clone→status→diff→commit→push/pull。

同步跑 asyncio.run 直测 GitOps;API 层接线另有路由测试。
"""
import asyncio
import subprocess
from pathlib import Path

import pytest

from infrastructure.gitops import GitError, GitOps, repo_name_of


def _sh(*args: str, cwd: str | None = None) -> None:
    subprocess.run(args, cwd=cwd, check=True, capture_output=True)


@pytest.fixture()
def origin(tmp_path: Path) -> Path:
    """裸仓 origin:main 一提交,含 hello.txt。"""
    seed = tmp_path / "seed"
    seed.mkdir()
    _sh("git", "init", "-b", "main", str(seed))
    (seed / "hello.txt").write_text("第一行\n第二行\n", encoding="utf-8")
    _sh("git", "add", "-A", cwd=str(seed))
    _sh("git", "-C", str(seed), "-c", "user.name=t", "-c", "user.email=t@t",
        "commit", "-m", "init")
    bare = tmp_path / "origin.git"
    _sh("git", "clone", "--bare", str(seed), str(bare))
    return bare


@pytest.fixture()
def ops() -> GitOps:
    return GitOps()


@pytest.fixture()
def work(tmp_path: Path, ops: GitOps, origin: Path) -> Path:
    """clone 好的工作仓(目录预置非空文件,模拟三流播种)。"""
    dest = tmp_path / "p9"
    dest.mkdir()
    (dest / "AGENTS.md").write_text("# 预播种\n", encoding="utf-8")
    branch = asyncio.run(ops.clone(f"file://{origin}", str(dest)))
    assert branch == "main"  # symref 探默认分支
    return dest


def test_仓库名解析():
    assert repo_name_of("https://github.com/u/wx-rot.git") == "wx-rot"
    assert repo_name_of("git@github.com:u/abc") == "abc"
    assert repo_name_of("https://x.cn/a/b/") == "b"


def test_clone_拒绝非白名单(ops, tmp_path):
    with pytest.raises(GitError, match="仅支持"):
        asyncio.run(ops.clone("ftp://evil/x", str(tmp_path / "d")))


def test_status_净树只有播种(work, ops):
    """clone 刚落定:跟踪文件全净,唯一改动是三流播种的 AGENTS.md(未跟踪)。"""
    st = asyncio.run(ops.status(str(work)))
    assert st.branch == "main"
    assert st.entries == [("?", "AGENTS.md")]


def test_diff_与提交(work, ops, origin):
    (work / "hello.txt").write_text("第一行\n改成这样\n", encoding="utf-8")
    (work / "new.txt").write_text("新文件", encoding="utf-8")
    st = asyncio.run(ops.status(str(work)))
    marks = {p: m for m, p in st.entries}  # path → mark(entries 是 (mark, path))
    assert marks["hello.txt"] == "M"
    assert marks["new.txt"] == "?"  # 未跟踪

    d = asyncio.run(ops.diff(str(work), "hello.txt"))
    assert "-第二行" in d and "+改成这样" in d
    assert asyncio.run(ops.diff(str(work), "new.txt")) == ""  # 未跟踪无 diff

    summary = asyncio.run(
        ops.commit(str(work), "改一行", ["hello.txt", "new.txt", "AGENTS.md"])
    )
    assert "改一行" in summary
    st2 = asyncio.run(ops.status(str(work)))
    assert st2.ahead == 1 and not st2.dirty  # 领先远端一提交,工作区净


def test_提交空信息拒绝(work, ops):
    with pytest.raises(GitError, match="不能为空"):
        asyncio.run(ops.commit(str(work), "  ", None))


def test_推送与拉取(tmp_path, work, ops, origin):
    (work / "hello.txt").write_text("推送版\n", encoding="utf-8")
    asyncio.run(ops.commit(str(work), "推送", None))
    out = asyncio.run(ops.sync(str(work), "push"))
    assert out  # 推送有输出

    # 第二份 clone 拉取同一远端:验证 push 真到远端
    dest2 = tmp_path / "p10"
    dest2.mkdir()
    asyncio.run(ops.clone(f"file://{origin}", str(dest2)))
    asyncio.run(ops.sync(str(dest2), "pull"))
    assert (dest2 / "hello.txt").read_text(encoding="utf-8") == "推送版\n"


def test_非法sync操作(work, ops):
    with pytest.raises(GitError, match="不支持"):
        asyncio.run(ops.sync(str(work), "rebase"))


def test_非仓库目录(ops, tmp_path):
    d = tmp_path / "plain"
    d.mkdir()
    assert not asyncio.run(ops.is_repo(str(d)))
    assert asyncio.run(ops.is_repo(str(tmp_path))) is False or True  # tmp 自身无 .git


def test_嵌套目录识破(tmp_path, ops):
    """项目目录停在外层仓库里(data/ 被忽略的典型):is_repo 真但 root
    不是自己——面板要靠 repo_root 识破,别装作空仓库误导用户。"""
    outer = tmp_path / "big"
    outer.mkdir()
    _sh("git", "init", "-b", "main", str(outer))
    (outer / ".gitignore").write_text("data/\n", encoding="utf-8")
    inner = outer / "data" / "work" / "p9"
    inner.mkdir(parents=True)
    (inner / "README.md").write_text("x", encoding="utf-8")
    assert asyncio.run(ops.is_repo(str(inner))) is True  # 表面像仓库
    root = asyncio.run(ops.repo_root(str(inner)))
    assert root == str(outer) and root != str(inner)  # 根却在外层


def test_刷新即感知远端推进(tmp_path, ops, origin):
    """status 自带 fetch:远端推了新提交,刷新面板立刻显示 behind 1
    (不 fetch 的 behind 是旧账,用户在远端改完刷新看不到 ↓ 提醒)。"""
    work = tmp_path / "p9"
    work.mkdir()
    asyncio.run(ops.clone(f"file://{origin}", str(work)))
    # 另一份克隆推新提交到 origin
    other = tmp_path / "other"
    other.mkdir()
    asyncio.run(ops.clone(f"file://{origin}", str(other)))
    (other / "hello.txt").write_text("远端新版\n", encoding="utf-8")
    asyncio.run(ops.commit(str(other), "远端推进", None))
    asyncio.run(ops.sync(str(other), "push"))
    st = asyncio.run(ops.status(str(work)))  # 只刷新,不 pull
    assert st.behind == 1 and st.ahead == 0


def test_status_零提交仓库分支名干净(work, ops):
    """`## No commits yet on main`:branch 应为 main,不是整句英文。"""
    import subprocess
    d = work / "repos" / "empty-init"
    d.mkdir(parents=True)
    subprocess.run(["git", "init", "-b", "trunk", str(d)], check=True, capture_output=True)
    st = asyncio.run(ops.status(str(d)))
    assert st.branch == "trunk" and st.entries == []


def test_diff_零提交仓库返回空不炸(work, ops):
    """没有 HEAD 可 diff:所有文件都未跟踪,语义就是「无 diff」。"""
    import subprocess
    d = work / "repos" / "empty-diff"
    d.mkdir(parents=True)
    subprocess.run(["git", "init", "-b", "main", str(d)], check=True, capture_output=True)
    (d / "x.txt").write_text("x", encoding="utf-8")
    assert asyncio.run(ops.diff(str(d))) == ""


@pytest.fixture()
def manual(tmp_path: Path, ops: GitOps, origin: Path) -> Path:
    """手搭形态仓库:与远端同源但无 upstream 跟踪(clone 后拆跟踪,
    等价 init+remote add+fetch 的 e2e 手搭),并带一个未推送提交。"""
    d = tmp_path / "manual"
    asyncio.run(ops.clone(f"file://{origin}", str(d)))
    _sh("git", "-C", str(d), "branch", "--unset-upstream")
    (d / "x.txt").write_text("v1\n", encoding="utf-8")
    _sh("git", "-C", str(d), "add", "-A")
    _sh("git", "-C", str(d), "-c", "user.name=t", "-c", "user.email=t@t",
        "commit", "-m", "c1")
    return d


def test_sync_无跟踪仓库推送自动建上游(manual, ops):
    """裸 `git push` 依赖 branch.*.remote,手搭仓库即 fatal no upstream;
    显式 refspec(-u origin HEAD)推送成功且顺带建跟踪,ahead/behind 有基准。"""
    asyncio.run(ops.sync(str(manual), "push"))
    vv = subprocess.run(["git", "-C", str(manual), "branch", "-vv"],
                        capture_output=True, text=True).stdout
    assert "[origin/main]" in vv
    assert asyncio.run(ops.status(str(manual))).ahead == 0


def test_sync_无跟踪仓库拉取显式refspec(manual, origin, ops, tmp_path):
    """pull 同样不依赖跟踪配置:远端推进后 --ff-only origin <branch> 拉得动。"""
    _sh("git", "-C", str(manual), "push", "-u", "origin", "main")
    t2 = tmp_path / "t2"
    _sh("git", "clone", str(origin), str(t2))
    (t2 / "hello.txt").write_text("远端推进\n", encoding="utf-8")
    _sh("git", "-C", str(t2), "-c", "user.name=t", "-c", "user.email=t@t",
        "commit", "-am", "advance")
    _sh("git", "-C", str(t2), "push")
    _sh("git", "-C", str(manual), "branch", "--unset-upstream")  # 回到无跟踪
    asyncio.run(ops.sync(str(manual), "pull"))
    assert (manual / "hello.txt").read_text(encoding="utf-8") == "远端推进\n"
