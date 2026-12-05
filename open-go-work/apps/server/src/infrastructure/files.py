"""项目工作区文件浏览与读写(管理台「文件」页的引擎)。

红线:一切 path 解析后必须落在项目 cwd 内——../ 穿越、symlink 出逃一律
PermissionError(路由转 404);这是公网管理台,只信 resolve 后的边界。
读三态:text(64KB 截断)/ image(base64 data URL,2MB 上限)/ binary(只标识)。
"""
from __future__ import annotations

import base64
import mimetypes
from pathlib import Path

from domain.files import FileContent, FileEntry

TEXT_LIMIT = 64 * 1024
IMAGE_LIMIT = 2 * 1024 * 1024
LIST_LIMIT = 500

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
