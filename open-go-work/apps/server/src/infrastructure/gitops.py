"""git 子进程封装:仓库导入与人类的 git 操作(status/diff/commit/sync)。

全部 create_subprocess_exec 数组传参不走 shell——URL/路径/消息天然无
注入面;输出 UTF-8 容错解码(git 对二进制与带引号路径会吐非 UTF-8)。
超时按操作分档:fetch 分钟级,其余秒级,防管理台挂死在远端抖动上。

clone 不用 `git clone`:项目目录已播种三流(ADR-002)非空,clone 要求
空目录会直接失败——改走 init + remote + fetch + checkout,顺便把默认
分支(ls-remote --symref)与上游跟踪配好,ahead/behind 才有得显示。
"""
from __future__ import annotations

import asyncio
import contextlib
import re
from dataclasses import dataclass, field

from application.ports import GitCommandResult, GitCommandRunner

_FETCH_TIMEOUT = 240  # 大仓完整 fetch 的分钟级预算
_FAST_TIMEOUT = 30  # status/diff/commit 本地操作
_SYNC_TIMEOUT = 60  # push/pull 走网络

# 远端白名单:file:// 供测试用裸仓自洽(不碰网),生产走 https/ssh
_ALLOWED_PREFIXES = ("https://", "http://", "git://", "ssh://", "git@", "file://")


class GitError(RuntimeError):
    """git 非零退出/超时/不支持的位置——message 直接面向用户展示。"""


@dataclass
class GitStatus:
    branch: str = ""
    ahead: int = 0
    behind: int = 0
    # (mark, path):mark 取 staged 优先(M/A/D/R/C),未跟踪 "?"
    entries: list[tuple[str, str]] = field(default_factory=list)

    @property
    def dirty(self) -> bool:
        return bool(self.entries)


def repo_name_of(url: str) -> str:
    """从远端地址取仓库名(去 .git):导入时缺省项目名。"""
    tail = url.rstrip("/").rsplit("/", 1)[-1]
    return re.sub(r"\.git$", "", tail) or "导入项目"


class LocalGitRunner:
    """本机 git 子进程(GitCommandRunner 的本地实现)。"""

    async def run(self, cwd: str | None, args: list[str], timeout: int) -> GitCommandResult:
        argv = ["git"]
        if cwd:
            argv += ["-C", cwd]
        argv += args
        proc = await asyncio.create_subprocess_exec(
            *argv,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            out, err = await asyncio.wait_for(proc.communicate(), timeout)
        except TimeoutError:
            proc.kill()
            raise
        return GitCommandResult(
            proc.returncode if proc.returncode is not None else -1,
            out.decode("utf-8", "replace"),
            err.decode("utf-8", "replace"),
        )


class GitOps:
    def __init__(
        self, fetch_timeout: int = _FETCH_TIMEOUT, *, runner: GitCommandRunner | None = None
    ) -> None:
        self._fetch_timeout = fetch_timeout
        # 命令执行端口:服务器项目走本机子进程,远端项目注入节点 git.run 实现
        self._runner = runner or LocalGitRunner()

    async def _run(
        self, cwd: str | None, *args: str, timeout: int = _FAST_TIMEOUT
    ) -> str:
        try:
            result = await self._runner.run(cwd, list(args), timeout)
        except TimeoutError:
            raise GitError(f"git {args[0]} 超时({timeout}s),远端可能无响应") from None
        if result.code != 0:
            detail = result.stderr.strip() or result.stdout.strip()
            raise GitError(detail[:500] or f"git {args[0]} 退出码 {result.code}")
        return result.stdout

    async def is_repo(self, cwd: str) -> bool:
        try:
            r = await self._run(cwd, "rev-parse", "--is-inside-work-tree")
            return r.strip() == "true"
        except GitError:
            return False

    async def repo_root(self, cwd: str) -> str | None:
        """工作树根(toplevel);非仓库 None。嵌套判定靠它:项目目录
        深处停在外层仓库里(如 data/ 被外层 .gitignore 忽略),status
        永远空列表——这类"假仓库"必须识破,否则面板误导用户。"""
        try:
            r = await self._run(cwd, "rev-parse", "--show-toplevel")
            return r.strip() or None
        except GitError:
            return None

    async def clone(self, url: str, dest: str, branch: str | None = None) -> str:
        """把远端检出到 dest(允许非空,兼容三流播种);返回落定分支名。"""
        url = url.strip()
        if not url.startswith(_ALLOWED_PREFIXES):
            raise GitError("仅支持 https://、git@、ssh:// 等 git 远端地址")
        await self._run(None, "init", dest)
        await self._run(dest, "remote", "add", "origin", url)
        if not branch:
            # 远端默认分支未必叫 main:--symref 一问便知,省得瞎猜
            sym = await self._run(dest, "ls-remote", "--symref", "origin", "HEAD")
            m = re.search(r"ref: refs/heads/(\S+)", sym)
            branch = m.group(1) if m else "main"
        await self._run(
            dest, "fetch", "--tags", "origin", branch, timeout=self._fetch_timeout
        )
        await self._run(dest, "checkout", "-B", branch, "FETCH_HEAD")
        # 上游跟踪:push/pull 不带参数,ahead/behind 才有基准
        await self._run(
            dest, "branch", "--set-upstream-to", f"origin/{branch}", branch
        )
        return branch

    async def status(self, cwd: str) -> GitStatus:
        # 先 fetch 再 status:不 fetch 的 ahead/behind 是旧账——远端推进后
        # 刷新看不到 ↓ 提醒,用户以为面板坏了。fetch 失败静默:离线时
        # 退化为纯本地视角,不为刷新弹网络错
        with contextlib.suppress(Exception):
            await self._run(cwd, "fetch", "--quiet", "origin", timeout=15)
        # quotepath=false:中文路径原样 UTF-8 输出(默认会转义成 "\345\236\203",
        # 拿去当 pathspec 匹配/clean 删除全对不上)
        raw = await self._run(
            cwd, "-c", "core.quotepath=false", "status", "--porcelain=v1", "-b"
        )
        st = GitStatus()
        for line in raw.splitlines():
            if line.startswith("##"):
                head = line[3:]
                bracket = ""
                if "[" in head:
                    head, _, bracket = head.partition("[")
                    bracket = bracket.rstrip("]")
                if head.startswith("No commits yet on "):
                    # "## No commits yet on main":split("...")[0] 是整句,得整段剥
                    st.branch = head[len("No commits yet on "):].strip()
                else:
                    st.branch = head.split("...")[0].strip()
                for part in bracket.split(","):
                    part = part.strip()
                    if part.startswith("ahead"):
                        st.ahead = int(part.split()[1])
                    elif part.startswith("behind"):
                        st.behind = int(part.split()[1])
            elif line.strip():
                x, y = line[0], line[1]
                mark = x if x not in " ?" else (y if y not in " ?" else "?")
                path = line[3:]
                if " -> " in path:  # 重命名取新路径
                    path = path.split(" -> ")[1]
                st.entries.append((mark, path.strip('"')))
        return st

    async def diff(self, cwd: str, path: str | None = None) -> str:
        """工作区相对 HEAD 的合并视图(staged+unstaged 一并);未跟踪不在内。

        零提交仓库没有 HEAD:一切皆未跟踪,返回空串而非让 git 炸 502。
        """
        try:
            await self._run(cwd, "rev-parse", "--verify", "--quiet", "HEAD")
        except GitError:
            return ""
        args = ["diff", "HEAD"]
        if path:
            args += ["--", path]
        return await self._run(cwd, *args)

    async def commit(self, cwd: str, message: str, paths: list[str] | None) -> str:
        if not message.strip():
            raise GitError("提交信息不能为空")
        await self._run(cwd, *(["add", "-A"] if not paths else ["add", "--", *paths]))
        await self._run(cwd, "commit", "-m", message.strip())
        return (await self._run(cwd, "log", "-1", "--oneline")).strip()

    async def discard(self, cwd: str, paths: list[str]) -> None:
        """放弃指定改动(Codex Review 的 per-file revert 语义,抄的最顺手的一招):
        跟踪文件还原到 HEAD,未跟踪(?)文件直接删。"""
        if not paths:
            raise GitError("未指定要放弃的文件")
        st = await self.status(cwd)
        known = {p: m for m, p in st.entries}  # path → mark(entries 是 (mark, path))
        tracked = [p for p in paths if known.get(p) not in (None, "?")]
        untracked = [p for p in paths if known.get(p) == "?"]
        if tracked:
            await self._run(cwd, "checkout", "HEAD", "--", *tracked)
        for p in untracked:
            await self._run(cwd, "clean", "-f", "--", p)

    async def sync(self, cwd: str, op: str) -> str:
        if op == "push":
            # 显式 refspec + -u:裸 push 依赖 branch.*.remote 跟踪配置,
            # repos/ 手搭仓库(init+remote add)没有它——fatal no upstream。
            # -u 顺带建立跟踪,面板的 ahead/behind 从此有基准
            out = await self._run(cwd, "push", "-u", "origin", "HEAD",
                                  timeout=_SYNC_TIMEOUT)
        elif op == "pull":
            branch = (await self._run(cwd, "rev-parse", "--abbrev-ref", "HEAD")).strip()
            out = await self._run(cwd, "pull", "--ff-only", "origin", branch,
                                  timeout=_SYNC_TIMEOUT)
        else:
            raise GitError(f"不支持的操作:{op}")
        return out.strip() or "OK"
