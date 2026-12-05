"""git 域路由:导入建项目 + 人类 git 操作(repos/status/diff/commit/discard/sync)。

12-05 routes.py 拆分第一刀(42-agent 审计确认项落地):从 3368 行单体路由
按分节迁出,行为零变化;共享符号 _admin 单向引自主路由,由 main.py 挂载。
形态抄 Codex Review/Cursor SCM 的公共集:看 diff → 圈定提交/放弃 → 同步。
gitops 经 app.state 注入(路由不见 infra);GitError 类也挂 state,
精确捕获后 message 原样透传——它本就是面向用户措辞的。
"""
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query, Request

from api.auth import require_admin as _admin  # 薄代理同源(api/routes._admin 的本体)
from api.schemas import (
    GitCommitIn,
    GitDiffItem,
    GitDiscardIn,
    GitEntryItem,
    GitImportIn,
    GitRepoItem,
    GitRepoList,
    GitResultItem,
    GitStatusItem,
    GitSyncIn,
)
from application.ports import ProjectStore

router = APIRouter()


@router.post("/api/projects/import", response_model=None)
async def projects_import(request: Request, body: GitImportIn) -> object:
    """git 远端导入建项目:检出到 work/p{id}(项目即仓库根),三流目录
    与仓库共存。fetch 失败回滚项目行(purge),不留半截壳。"""
    _admin(request)
    store: ProjectStore = request.app.state.projects
    sender = body.sender.strip() or "admin"  # 网页导入无 wxid,归 admin
    name = (body.name.strip() or request.app.state.repo_name(body.url))[:32]
    if store.find_by_name(sender, name):
        raise HTTPException(409, f"同名项目「{name}」已存在")
    p = store.create(sender, name)  # create 内播种三流,clone 兼容非空目录
    try:
        branch = await request.app.state.gitops.clone(
            body.url.strip(), p.cwd, body.branch.strip() or None
        )
    except request.app.state.git_error as e:
        store.purge(p.id)
        raise HTTPException(502, f"导入失败:{e}") from e
    return {"ok": True, "project": {"id": p.id, "name": p.name, "branch": branch}}


def _git_project(request: Request, project_id: int):
    projects: ProjectStore = request.app.state.projects
    project = next((p for p in projects.list_all() if p.id == project_id), None)
    if project is None:
        raise HTTPException(404, f"项目 {project_id} 不存在")
    return project


def _repo_dir(project, repo: str) -> Path:
    """git 端点的操作目录:repo 空 = 项目根;否则相对项目根的仓库路径。

    resolve 后必须仍在项目内(防 ../ 穿越),且目录要真实存在;
    pathspec/diff 的 path 都相对此目录——选了子仓库即相对子仓库根。
    """
    root = Path(project.cwd).resolve()
    if not repo:
        return root
    p = (root / repo).resolve()
    if not p.is_relative_to(root):
        raise HTTPException(400, "非法仓库路径")
    if not p.is_dir():
        raise HTTPException(404, f"仓库 {repo} 不存在")
    return p


@router.get("/api/projects/{project_id}/git/repos", response_model=GitRepoList)
async def git_repos(request: Request, project_id: int) -> GitRepoList:
    """可选仓库清单:项目根本身(若是仓库)+ repos/ 直属工作树。

    判定必须是「目录自己就是仓库根」(toplevel==自身)——is-inside-work-tree
    会爬到外层大仓,忽略区里的普通目录跟着冒充仓库,点开只给嵌套提示。
    裸仓库(e2e 远端)没有工作树,toplevel 判定顺带滤掉;
    深于直属一层不扫——守住「项目根 OR repos/」的合法形态。
    """
    _admin(request)
    project = _git_project(request, project_id)
    gitops = request.app.state.gitops

    async def is_repo_root(p: Path) -> bool:
        root = await gitops.repo_root(str(p))
        return root is not None and Path(root).resolve() == p.resolve()

    out: list[GitRepoItem] = []
    if await is_repo_root(Path(project.cwd)):
        out.append(GitRepoItem(path="", name="项目根"))
    repos_dir = Path(project.cwd) / "repos"
    if repos_dir.is_dir():
        for d in sorted(repos_dir.iterdir()):
            if d.is_dir() and await is_repo_root(d):
                out.append(GitRepoItem(path=f"repos/{d.name}", name=d.name))
    return GitRepoList(repos=out)


@router.get("/api/projects/{project_id}/git/status", response_model=GitStatusItem)
async def git_status(
    request: Request, project_id: int, repo: str = Query("")
) -> GitStatusItem:
    """工作区状态:分支/领先落后/改动清单(mark 语义同 Cursor SCM)。"""
    _admin(request)
    project = _git_project(request, project_id)
    gitops = request.app.state.gitops
    cwd = str(_repo_dir(project, repo))
    root = await gitops.repo_root(cwd)
    if root is None:
        return GitStatusItem(is_repo=False, branch="", ahead=0, behind=0, entries=[])
    if Path(root).resolve() != Path(cwd).resolve():
        # 嵌在外层仓库里(典型:work 目录落在大仓的忽略区):status 只会
        # 反映外层且永远看不到本项目文件——如实相告,不装作空仓库
        return GitStatusItem(
            is_repo=False, nested_root=root, branch="", ahead=0, behind=0, entries=[]
        )
    try:
        st = await gitops.status(cwd)
    except request.app.state.git_error as e:
        raise HTTPException(502, str(e)) from e
    return GitStatusItem(
        is_repo=True,
        branch=st.branch,
        ahead=st.ahead,
        behind=st.behind,
        entries=[GitEntryItem(mark=m, path=p) for m, p in st.entries],
    )


@router.get("/api/projects/{project_id}/git/diff", response_model=GitDiffItem)
async def git_diff(
    request: Request, project_id: int, path: str = Query(""), repo: str = Query("")
) -> GitDiffItem:
    """单文件 diff(相对 HEAD 合并视图);未跟踪文件无 diff,前端自会标注。"""
    _admin(request)
    project = _git_project(request, project_id)
    try:
        d = await request.app.state.gitops.diff(str(_repo_dir(project, repo)), path or None)
    except request.app.state.git_error as e:
        raise HTTPException(502, str(e)) from e
    return GitDiffItem(diff=d)


@router.post("/api/projects/{project_id}/git/commit", response_model=GitResultItem)
async def git_commit(
    request: Request, project_id: int, body: GitCommitIn, repo: str = Query("")
) -> GitResultItem:
    """提交:paths 空 = 全部(smart commit,同 Cursor);返回 oneline 摘要。"""
    _admin(request)
    project = _git_project(request, project_id)
    try:
        summary = await request.app.state.gitops.commit(
            str(_repo_dir(project, repo)), body.message, body.paths or None
        )
    except request.app.state.git_error as e:
        raise HTTPException(400, str(e)) from e
    return GitResultItem(summary=summary)


@router.post("/api/projects/{project_id}/git/discard", response_model=None)
async def git_discard(
    request: Request, project_id: int, body: GitDiscardIn, repo: str = Query("")
) -> object:
    """放弃改动(Codex per-file revert 语义):跟踪文件还原 HEAD,未跟踪删除。"""
    _admin(request)
    project = _git_project(request, project_id)
    try:
        await request.app.state.gitops.discard(str(_repo_dir(project, repo)), body.paths)
    except request.app.state.git_error as e:
        raise HTTPException(400, str(e)) from e
    return {"ok": True}


@router.post("/api/projects/{project_id}/git/sync", response_model=GitResultItem)
async def git_sync(
    request: Request, project_id: int, body: GitSyncIn, repo: str = Query("")
) -> GitResultItem:
    """push / pull(--ff-only,不制造惊喜 merge)。"""
    _admin(request)
    project = _git_project(request, project_id)
    try:
        summary = await request.app.state.gitops.sync(
            str(_repo_dir(project, repo)), body.op)
    except request.app.state.git_error as e:
        raise HTTPException(502, str(e)) from e
    return GitResultItem(summary=summary)
