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

import contextlib
import json
import os
import re
import shutil
from pathlib import Path

from domain.timeutil import now_utc, to_display

LAYOUT_DIRS = ("uploads", "deliver", "tmp", "repos")

# ---- 项目模板(2026-12-11 文件化:控制面是真源,更新模板不再动代码) ----
# 模板目录随 data/ 走(备份/换机天然带上);出厂默认只在文件缺失时落一份。
# 渲染用 replace 而非 str.format:模板是用户可编辑文本,含 { } 的代码示例
# 不能炸渲染。
NAME_PLACEHOLDER = "{name}"

# Workflow 外化 hook(ADR-003 二期):PostToolUse(Workflow/Agent)→ 唤醒服务
# watcher。单源模式:本体在平台目录(只读),各项目 .claude/hooks/ 放符号
# 链接,settings.json 的 command 指向链接——项目内所见即所得,升级只改
# 本体一处,零拷贝零漂移。用户全局 ~/.claude/ 一个字节不动。
_HOOK_SCRIPT = Path(__file__).resolve().parents[2] / "hooks" / "wf_event.py"
_HOOK_MATCHER = "Workflow|Agent"

_AGENTS_TEMPLATE = """# {name}

## 目标

(一句话:这个项目要做成什么)

## 三流约定

- `uploads/`:用户上传的输入,只读,不要写入
- `deliver/`:要交付给用户的东西放这里(分享链接从这里取)
- `tmp/`:草稿与中间产物,可随时清理
- `repos/`:代码仓库

## 交付推送约定(微信)

把要交付的文件写进 `deliver/`,并在回复正文里给出该文件的**绝对路径**
(如 `/home/admin/.../deliver/报告.md`)——平台检测到路径即自动将文件推送到用户微信。
只写文件不提路径 = 不推送。单文件 ≤20MiB,单轮最多 3 个。

## 约束

(写给数字员工的规矩,按需补充)
"""

# 模板 id 白名单:目录名成分(防路径穿越),新模板加这里
_TEMPLATE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
DEFAULT_TEMPLATE_ID = "default"


def templates_root() -> Path:
    """模板根:apps/server/data/templates/projects/。

    OGW_TEMPLATES_ROOT 环境变量可覆盖(测试隔离/自定义位置)。"""
    env = os.environ.get("OGW_TEMPLATES_ROOT")
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[2] / "data" / "templates" / "projects"


def valid_template_id(template_id: str) -> bool:
    return bool(_TEMPLATE_ID_RE.match(template_id))


def template_file(template_id: str) -> Path:
    return templates_root() / template_id / "AGENTS.md"


def read_template(template_id: str = DEFAULT_TEMPLATE_ID) -> str:
    """读模板正文;default 缺文件时返回出厂默认(纯读不落盘——渲染路径
    不能写仓库目录;落盘归 list/write 管理面)。"""
    path = template_file(template_id)
    if path.exists():
        return path.read_text(encoding="utf-8")
    if template_id == DEFAULT_TEMPLATE_ID:
        return _AGENTS_TEMPLATE
    raise FileNotFoundError(f"project template not found: {template_id}")


def write_template(template_id: str, body: str) -> None:
    path = template_file(template_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")


def list_template_ids() -> list[str]:
    """已有模板目录扫描,default 恒在(缺则自愈落默认)。"""
    root = templates_root()
    ids = sorted(
        p.parent.name for p in root.glob("*/AGENTS.md") if valid_template_id(p.parent.name)
    )
    if DEFAULT_TEMPLATE_ID not in ids:
        write_template(DEFAULT_TEMPLATE_ID, _AGENTS_TEMPLATE)
        ids = sorted([*ids, DEFAULT_TEMPLATE_ID])
    return ids


def render_agents_md(
    name: str, fallback: str = "", template_id: str = DEFAULT_TEMPLATE_ID
) -> str:
    """项目契约正文 = 模板文件 + 项目名替换。

    项目名压成单行:多行名可向 AGENTS.md(CC 的指令上下文)注入伪造
    段落,注入面必须封死。replace 语义:模板里的 { } 原样保留。"""
    safe_name = " ".join((name or fallback).split())
    return read_template(template_id).replace(NAME_PLACEHOLDER, safe_name)


def seed_project_layout(root: Path, name: str = "") -> None:
    """建项目时播种标准布局;幂等,已存在不动。"""
    root.mkdir(parents=True, exist_ok=True)
    for d in LAYOUT_DIRS:
        (root / d).mkdir(exist_ok=True)
    am = root / "AGENTS.md"
    if not am.exists():
        am.write_text(render_agents_md(name, root.name), encoding="utf-8")
    _seed_project_hooks(root)


def _seed_project_hooks(root: Path) -> None:
    """项目级 hooks 注入(幂等合并):已有自定义 hooks 原样保留。

    单源:本体在平台目录(chmod 444 只读),项目内放符号链接,
    command 指向链接;历史注入过的 wf_event.sh 条目一并迁移清理。
    配置损坏(非 JSON)时跳过不炸——播种是幂等基建,不做破坏性修复。
    """
    p = root / ".claude" / "settings.json"
    try:
        cfg = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
        if not isinstance(cfg, dict):
            return
    except (OSError, json.JSONDecodeError):
        return
    hooks = cfg.setdefault("hooks", {})
    posts = hooks.setdefault("PostToolUse", [])
    if not isinstance(posts, list):
        return
    # 只读链接:.claude/hooks/wf_event.py → 平台本体
    link = root / ".claude" / "hooks" / _HOOK_SCRIPT.name
    try:
        link.parent.mkdir(parents=True, exist_ok=True)
        if not (link.exists() or link.is_symlink()):
            link.symlink_to(_HOOK_SCRIPT)
    except OSError:
        pass
    # 本体只读:浏览器/编辑器写链接即写本体,无写位拒绝(误改防呆)
    with contextlib.suppress(OSError):
        _HOOK_SCRIPT.chmod(0o555)  # r-x:只读但可执行(444 会连执行位清掉,hook 直接拒跑)
    # 历史迁移:清掉旧 sh 条目,注入指链接的新条目
    def _is_ours(e: dict) -> bool:
        return e.get("matcher") == _HOOK_MATCHER and any(
            str(h.get("command", "")).endswith(("wf_event.py", "wf_event.sh"))
            for h in e.get("hooks", []) if isinstance(h, dict))
    posts[:] = [e for e in posts if not (isinstance(e, dict) and _is_ours(e))]
    posts.append({"matcher": _HOOK_MATCHER, "hooks": [{
        "type": "command", "command": str(link), "timeout": 5}]})
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


class ProjectAssetManager:
    """ProjectAssets 协议实现:布局播种 + 附件归一搬运。"""

    def __init__(self, upload_root: Path) -> None:
        self._upload_root = upload_root

    def seed_layout(self, cwd: str, name: str) -> None:
        seed_project_layout(Path(cwd), name)

    # ---- 模板管理(ProjectAssets 协议):api 层只认这里,不直碰模块函数 ----
    def list_templates(self) -> list[str]:
        return list_template_ids()

    def read_template(self, template_id: str) -> str:
        return read_template(template_id)

    def save_template(self, template_id: str, body: str) -> None:
        if not valid_template_id(template_id):
            raise ValueError(f"非法模板 id:{template_id}")
        write_template(template_id, body)

    def valid_template_id(self, template_id: str) -> bool:
        return valid_template_id(template_id)

    def reseed_local(self, cwd: str, name: str, template_id: str) -> str:
        """本地项目刷新:三流补齐 + AGENTS.md 按模板覆盖重写,返回正文。"""
        root = Path(cwd)
        root.mkdir(parents=True, exist_ok=True)
        for d in LAYOUT_DIRS:
            (root / d).mkdir(exist_ok=True)
        body = render_agents_md(name, root.name, template_id)
        (root / "AGENTS.md").write_text(body, encoding="utf-8")
        return body

    def adopt_uploads(self, cwd: str, paths) -> tuple[str, ...]:
        """暂存区路径搬入项目 uploads/(秒级时间戳_原名,移动语义)。

        防线三条:归属校验(resolve 后必须在暂存区内);符号链接与
        不存在的源拒搬(搬链接本体=清理后悬空);目标名 O_EXCL 原子
        占位——同秒并发的 check-then-act 竞态不再静默覆盖先落盘者。
        shutil.move 兜底跨设备(暂存区挂独立卷时 rename 抛 EXDEV)。
        """
        if not paths or not self._upload_root:
            return tuple(paths)
        up = Path(cwd) / "uploads"
        up.mkdir(parents=True, exist_ok=True)
        stamp = to_display(now_utc(), "%Y%m%d%H%M%S")
        root = Path(self._upload_root).resolve()
        out: list[str] = []
        for i, raw in enumerate(paths):
            src = Path(raw)
            if src.is_symlink() or not src.is_file():
                out.append(raw)  # 链接本体/幽灵路径:原样透传,不动
                continue
            if root not in src.resolve().parents:
                out.append(raw)  # 非暂存区:不动
                continue
            origin = src.name.split("_", 1)[-1] if "_" in src.name else src.name
            dest = up / f"{stamp}_{i}_{origin}"
            seq = 0
            while True:
                try:  # 原子占位:并发双方必有一方先占到这个名字
                    fd = os.open(dest, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
                except FileExistsError:
                    seq += 1
                    dest = up / f"{stamp}_{i}_{seq}_{origin}"
                    continue
                os.close(fd)
                break
            shutil.move(str(src), str(dest))  # move 覆盖占位;跨设备自动降级 copy
            out.append(str(dest))
        return tuple(out)
