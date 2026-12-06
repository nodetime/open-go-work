"""项目工作区文件浏览与读写(管理台「文件」页的引擎)。

红线:一切 path 解析后必须落在项目 cwd 内——../ 穿越、symlink 出逃一律
PermissionError(路由转 404);这是公网管理台,只信 resolve 后的边界。
读三态:text(64KB 截断)/ image(base64 data URL,2MB 上限)/ binary(只标识)。
"""
from __future__ import annotations

import base64
import mimetypes
import os
from pathlib import Path

from domain.files import (
    FileContent,
    FileEntry,
    FileSearchItem,
    FileSearchResult,
    GrepHit,
    GrepResult,
)

TEXT_LIMIT = 64 * 1024
IMAGE_LIMIT = 2 * 1024 * 1024
LIST_LIMIT = 500

# 搜索的预算与上限(2026-12-06 文件搜索,学 Orca #56404 的性能红线:
# 打字只走文件名、全文必须显式,两条链路各自有界,超限如实上报)
SEARCH_ITEM_LIMIT = 100          # 文件名命中上限
SEARCH_WALK_BUDGET = 50_000      # 目录树条目预算(超了→partial,「无结果」不可信)
GREP_TOTAL_LIMIT = 200           # 全文命中全局上限
GREP_PER_FILE_LIMIT = 20         # 单文件命中上限
GREP_FILE_LIMIT = 512 * 1024     # 全文只扫 <512KB 的文件
GREP_LINE_LIMIT = 200            # 命中行截断长度(字符)

# 递归搜索跳过的目录:.claude 特意不在名单(ADR-003:hooks 配置用户要能核对)
_SKIP_DIRS = {
    ".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build",
    ".next", ".nuxt", ".mypy_cache", ".pytest_cache", ".ruff_cache", ".vite",
    "target", ".idea", ".vscode", ".turbo", "coverage", ".cache", ".gradle",
    ".terraform", ".sass-cache", ".parcel-cache",
}

# 全文搜索跳过的后缀(明摆着的二进制/图片/压缩包,先按后缀免读)
_GREP_SKIP_EXTS = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".bmp", ".svgz", ".tif", ".tiff",
    ".mp3", ".mp4", ".wav", ".flac", ".ogg", ".webm", ".mov", ".avi", ".mkv",
    ".zip", ".gz", ".tar", ".tgz", ".bz2", ".xz", ".7z", ".rar", ".zst",
    ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".odt",
    ".exe", ".dll", ".so", ".dylib", ".bin", ".o", ".a", ".class", ".jar",
    ".woff", ".woff2", ".ttf", ".otf", ".eot", ".wasm", ".pyc", ".lock",
    ".db", ".sqlite", ".sqlite3", ".parquet", ".arrow", ".feather", ".npy", ".npz",
    ".ckpt", ".pt", ".pth", ".onnx", ".gguf",
}

_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp"}

# 项目内 hook 链接(ADR-003 单源模式)指向的平台本体:symlink resolve 后
# 落在项目外,会被边界校验拦下——精确放行这一个路径供浏览器查看;
# 通用穿越防线不变,写入由本体 555 权限物理拒绝
from infrastructure.project_layout import (  # noqa: E402  # ADR-003 单源:须先于下方常量解析
    _HOOK_SCRIPT,  # ADR-003 单源:导入即解析 hook 路径,须先于下方常量
)

_HOOK_SOURCE = Path(_HOOK_SCRIPT).resolve()


class SafeFileBrowser:
    def __init__(self, root: Path) -> None:
        self._root = Path(root).resolve()

    def _resolve(self, rel: str) -> Path:
        p = (self._root / rel).resolve() if rel else self._root
        if p != self._root and self._root not in p.parents and p != _HOOK_SOURCE:
            raise PermissionError(f"越界路径: {rel}")
        return p

    def list_dir(self, rel: str) -> list[FileEntry]:
        d = self._resolve(rel)
        if not d.is_dir():
            raise FileNotFoundError(rel)
        out: list[FileEntry] = []
        for c in sorted(d.iterdir(), key=lambda x: (not x.is_dir(), x.name)):
            # .claude 现在承载项目级 hooks 配置(ADR-003),放开显示:
            # 用户要能亲眼核对,不为运行时产物搞黑箱
            try:
                st = c.stat()
            except OSError:
                # 12-05 审计修复:悬空 symlink/失权项 stat 炸 FileNotFoundError,
                # 原样冒泡会让整目录列表 404(实验已复现)——降级为跳过该条
                continue
            out.append(FileEntry(c.name, c.is_dir(), st.st_size, st.st_mtime))
            if len(out) >= LIST_LIMIT:
                break
        return out

    def read_file(self, rel: str) -> FileContent:
        p = self._resolve(rel)
        if p.is_dir():
            raise IsADirectoryError(rel)
        if not p.is_file():
            raise FileNotFoundError(rel)
        size = p.stat().st_size
        if p.suffix.lower() in _IMAGE_EXTS:
            if size > IMAGE_LIMIT:
                return FileContent("binary", "", False, size)
            mime = mimetypes.guess_type(p.name)[0] or "image/png"
            b64 = base64.b64encode(p.read_bytes()).decode()
            return FileContent("image", f"data:{mime};base64,{b64}", False, size)
        # 12-05 审计修复:原实现全量 read_bytes()——大文件(实测工作区有
        # 91.5MB 转录、GB 级文件)点击即整文件进内存。判定/截断都只需要
        # 头部:流式读 TEXT_LIMIT 与 4KB 探针,size 已由 stat 拿到。
        with p.open("rb") as fh:
            head = fh.read(TEXT_LIMIT)
            probe = head[:4096]
            if b"\x00" not in probe and len(head) == TEXT_LIMIT:
                # 头部全读满且非二进制:再确认紧后 4KB 有无 NUL(跨界判定)
                fh.seek(TEXT_LIMIT)
                probe = fh.read(4096)
        if b"\x00" in probe:  # NUL 在头块即判二进制
            return FileContent("binary", "", False, size)
        head = head[:TEXT_LIMIT]
        try:
            text = head.decode("utf-8")
        except UnicodeDecodeError as e:
            # 仅截断边界劈开多字节字符(错误起点贴着边界)→ 丢残尾仍是文本;
            # 错误在中间/开头 → 整体非 UTF-8,按二进制处理
            if len(head) == TEXT_LIMIT and e.start >= TEXT_LIMIT - 3:
                text = head[: e.start].decode("utf-8")
            else:
                return FileContent("binary", "", False, size)
        return FileContent("text", text, size > TEXT_LIMIT, size)

    def write_text(self, rel: str, content: str) -> None:
        p = self._resolve(rel)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")

    def save_bytes(self, rel: str, data: bytes) -> None:
        p = self._resolve(rel)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)

    def mkdir(self, rel: str) -> None:
        self._resolve(rel).mkdir(parents=True, exist_ok=True)

    def exists(self, rel: str) -> bool:
        return self._resolve(rel).is_file()

    def delete(self, rel: str) -> None:
        import shutil

        p = self._resolve(rel)
        if p == self._root:
            raise PermissionError("不能删除项目根目录")
        if p.is_dir():
            shutil.rmtree(p)
        elif p.exists():
            p.unlink()
        else:
            raise FileNotFoundError(rel)

    # ------------------------------------------------------------ 搜索(2026-12-06)
    # 学 Orca #56404 的两条性能红线:文件名链路(打字即走)只做 os.walk +
    # 名字匹配,零文件 IO;全文链路(显式触发)才有逐文件读取,处处有上限。
    # walk 从 self._root 起且 followlinks=False:穿越/symlink 出逃在结构上
    # 不可能,不需要逐路径 _resolve(5 万条目预算下逐条 resolve 也太贵)。

    def search_names(self, q: str) -> FileSearchResult:
        """递归按文件名/路径匹配(不区分大小写)。

        排序:basename 前缀命中 < basename 包含 < 路径包含(更准的在前),
        同级按路径字典序稳定。目录也返回(前端可跳入);.claude 保留。
        """
        needle = q.strip().lower()
        if not needle:
            return FileSearchResult((), False, False)

        ranked: list[tuple[int, str, bool, int]] = []  # (档, path, is_dir, size)
        budget = SEARCH_WALK_BUDGET
        truncated = False
        for dirpath, dirnames, filenames in os.walk(self._root, followlinks=False):
            dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS]
            for name in [*dirnames, *filenames]:
                budget -= 1
                if budget < 0:
                    # 预算耗尽:树没走完——已有的命中照返回,partial 标「无结果不可信」
                    return _finish_names(ranked, truncated, SEARCH_ITEM_LIMIT, partial=True)
                rel = os.path.relpath(os.path.join(dirpath, name), self._root)
                low = rel.lower()
                base = name.lower()
                if base.startswith(needle):
                    tier = 0
                elif needle in base:
                    tier = 1
                elif needle in low:
                    tier = 2
                else:
                    continue
                try:
                    p = Path(dirpath) / name
                    st = p.stat()
                except OSError:
                    continue  # 悬空 symlink/失权项:与 list_dir 同策,跳过
                if len(ranked) >= SEARCH_ITEM_LIMIT:
                    truncated = True
                    continue  # 继续走完树以判定 partial,但不再收
                ranked.append((tier, rel, p.is_dir(), st.st_size))
        return _finish_names(ranked, truncated, SEARCH_ITEM_LIMIT, partial=False)

    def search_text(self, q: str) -> GrepResult:
        """全文搜索(不区分大小写,UTF-8):后缀黑名单 + NUL 探针判二进制,
        单文件/全局双上限,命中带 1-based 行号(前端 openAt 直接跳)。"""
        needle = q.strip()
        if len(needle) < 2:
            return GrepResult((), False)
        low = needle.lower()
        hits: list[GrepHit] = []
        truncated = False
        budget = SEARCH_WALK_BUDGET
        for dirpath, dirnames, filenames in os.walk(self._root, followlinks=False):
            dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS]
            budget -= len(dirnames) + len(filenames)
            if budget < 0:
                break  # 树太大:扫到哪算哪,截断标志兜底(不再标 partial,匹配已出的都真实)
            for name in filenames:
                if Path(name).suffix.lower() in _GREP_SKIP_EXTS:
                    continue
                p = Path(dirpath) / name
                try:
                    if p.stat().st_size > GREP_FILE_LIMIT:
                        continue
                    with p.open("rb") as fh:
                        probe = fh.read(4096)
                        if b"\x00" in probe:
                            continue
                        data = probe + fh.read()
                except OSError:
                    continue
                try:
                    text = data.decode("utf-8")
                except UnicodeDecodeError:
                    continue  # 非 UTF-8 文本(GBK 等):跳过不炸
                rel = os.path.relpath(p, self._root)
                per_file = 0
                for i, line in enumerate(text.splitlines(), 1):
                    if low in line.lower():
                        hits.append(GrepHit(rel, i, line.strip()[:GREP_LINE_LIMIT]))
                        per_file += 1
                        if per_file >= GREP_PER_FILE_LIMIT or len(hits) >= GREP_TOTAL_LIMIT:
                            truncated = True
                            break
                if len(hits) >= GREP_TOTAL_LIMIT:
                    return GrepResult(tuple(hits), truncated)
        return GrepResult(tuple(hits), truncated)


def _finish_names(
    ranked: list[tuple[int, str, bool, int]], truncated: bool, limit: int, *, partial: bool
) -> FileSearchResult:
    """排序收尾:档位升序 → 路径字典序;truncated 只在真超限时保留。"""
    ranked.sort(key=lambda r: (r[0], r[1]))
    real_truncated = truncated and len(ranked) >= limit
    return FileSearchResult(
        tuple(FileSearchItem(p, d, s) for _, p, d, s in ranked[:limit]),
        real_truncated,
        partial,
    )
