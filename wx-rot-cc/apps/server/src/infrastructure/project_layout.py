"""项目一级布局(项目级决策,2026-10-05 与用户对齐定案):

    uploads/  只读输入 · 唯一流入口(秒级时间戳_原名,永不覆盖)
    deliver/  交付出口 · oss-share 取料处
    tmp/      临时区 · 草稿/中间产物,可随时清
    repos/    代码区 · clone 的仓库/工程代码
    AGENTS.md 项目契约(CC 2.1.287 官方支持,数字员工的项目记忆)

三流:进(uploads,只读)→ 工作(tmp/repos/自由区)→ 出(deliver,只出)。
seed 幂等:目录已存在不报错,AGENTS.md 已存在不覆盖。
"""
from __future__ import annotations

from pathlib import Path

from domain.timeutil import now_utc, to_display

LAYOUT_DIRS = ("uploads", "deliver", "tmp", "repos")

_AGENTS_TEMPLATE = """# {name}

## 目标

(一句话:这个项目要做成什么)

## 三流约定

- `uploads/`:用户上传的输入,只读,不要写入
- `deliver/`:要交付给用户的东西放这里(分享链接从这里取)
- `tmp/`:草稿与中间产物,可随时清理
- `repos/`:代码仓库

## 约束

(写给数字员工的规矩,按需补充)
"""


def seed_project_layout(root: Path, name: str = "") -> None:
    """建项目时播种标准布局;幂等,已存在不动。"""
    root.mkdir(parents=True, exist_ok=True)
    for d in LAYOUT_DIRS:
        (root / d).mkdir(exist_ok=True)
    am = root / "AGENTS.md"
    if not am.exists():
        am.write_text(_AGENTS_TEMPLATE.format(name=name or root.name),
                      encoding="utf-8")


class ProjectAssetManager:
    """ProjectAssets 协议实现:布局播种 + 附件归一搬运。"""

    def __init__(self, upload_root: Path) -> None:
        self._upload_root = upload_root

    def seed_layout(self, cwd: str, name: str) -> None:
        seed_project_layout(Path(cwd), name)

    def adopt_uploads(self, cwd: str, paths) -> tuple[str, ...]:
        """暂存区路径搬入项目 uploads/(秒级时间戳_原名,移动语义)。"""
        if not paths or not self._upload_root:
            return tuple(paths)
        up = Path(cwd) / "uploads"
        up.mkdir(parents=True, exist_ok=True)
        stamp = to_display(now_utc(), "%Y%m%d%H%M%S")
        out: list[str] = []
        for i, raw in enumerate(paths):
            src = Path(raw)
            root = Path(self._upload_root).resolve()
            if root not in src.resolve().parents:
                out.append(raw)  # 非暂存区:不动
                continue
            origin = src.name.split("_", 1)[-1] if "_" in src.name else src.name
            stem = f"{stamp}_{i}_{origin}" if len(paths) > 1 else f"{stamp}_{origin}"
            dest = up / stem
            seq = 0
            while dest.exists():  # 同秒同名:序号防覆盖
                seq += 1
                dest = up / f"{stamp}_{i}_{seq}_{origin}"
            out.append(str(src.rename(dest)))
        return tuple(out)
