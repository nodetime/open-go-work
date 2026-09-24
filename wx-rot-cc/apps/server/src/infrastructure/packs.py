"""插件(pack)详情读取:manifest + 技能/指令/专家三分结构扫描。

CC 插件规范:pack 根下 .claude-plugin/plugin.json;skills/<名>/SKILL.md、
commands/*.md、agents/*.md 均为 YAML frontmatter(name/description)+ Markdown
正文。产品语映射:skills=技能、commands=指令、agents=专家(前端双术语展示)。
"""
from __future__ import annotations

import contextlib
import json
from dataclasses import dataclass
from pathlib import Path

BODY_LIMIT = 4 * 1024


@dataclass(frozen=True, slots=True)
class PackMember:
    """包内一个成员(技能/指令/专家):frontmatter + 正文预览。"""

    name: str
    description: str
    body: str


@dataclass(frozen=True, slots=True)
class PackDetail:
    name: str
    description: str
    version: str
    skills: list[PackMember]
    commands: list[PackMember]
    agents: list[PackMember]
    connectors: list[PackMember] = ()  # type: ignore[assignment]  # .mcp.json servers
    has_hooks: bool = False  # hooks/hooks.json 存在


def _parse_md(path: Path) -> PackMember:
    """SKILL.md/命令/专家定义:frontmatter(name/description)+ 正文预览。"""
    text = path.read_text(encoding="utf-8", errors="ignore")
    name, desc, body = path.stem, "", text
    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) >= 3:
            for line in parts[1].strip().splitlines():
                if ":" not in line:
                    continue
                k, v = line.split(":", 1)
                v = v.strip().strip('"').strip("'")
                if k.strip() == "name":
                    name = v
                elif k.strip() == "description":
                    desc = v
            body = parts[2].strip()
    return PackMember(name=name, description=desc, body=body[:BODY_LIMIT])


def read_dir_commands(root: Path) -> list[PackMember]:
    """读目录下 commands/*.md(项目工作区传 .claude;结构与包内一致)。

    项目级指令在 CC 里以短名生效(headless 实测 /daily 直达),无需包前缀。
    """
    d = Path(root) / "commands"
    if not d.is_dir():
        return []
    return [_parse_md(c) for c in sorted(d.glob("*.md"))]


def read_pack_detail(pack_root: Path, name: str) -> PackDetail:
    """读取一个包的三分结构;名字必须落在 pack 根内(防穿越)。"""
    root = Path(pack_root).resolve()
    pdir = (root / name).resolve()
    if not name or Path(name).name != name or not pdir.is_dir() \
            or root not in pdir.parents:
        raise FileNotFoundError(name)

    manifest: dict = {}
    mf = pdir / ".claude-plugin" / "plugin.json"
    if mf.is_file():
        with contextlib.suppress(json.JSONDecodeError, OSError):
            manifest = json.loads(mf.read_text(encoding="utf-8"))

    skills = [
        _parse_md(md) for md in sorted((pdir / "skills").glob("*/SKILL.md"))
    ] if (pdir / "skills").is_dir() else []
    commands = [
        _parse_md(c) for c in sorted((pdir / "commands").glob("*.md"))
    ] if (pdir / "commands").is_dir() else []
    agents = [
        _parse_md(a) for a in sorted((pdir / "agents").glob("*.md"))
    ] if (pdir / "agents").is_dir() else []
    connectors: list[PackMember] = []
    mcpf = pdir / ".mcp.json"
    if mcpf.is_file():
        with contextlib.suppress(json.JSONDecodeError, OSError):
            servers = json.loads(
                mcpf.read_text(encoding="utf-8")).get("mcpServers", {})
            for key, cfg in servers.items():
                headers = cfg.get("headers")
                auth = (headers.get("Authorization", "") if isinstance(
                    headers, dict) else "")
                desc = " ".join(filter(None, [
                    str(cfg.get("command", "")),
                    " ".join(cfg.get("args", [])) if isinstance(
                        cfg.get("args"), list) else "",
                    str(cfg.get("url", "")),
                    str(auth),  # ${ENV} 引用字面量,非明文
                ])).strip()
                connectors.append(PackMember(
                    name=key, description=desc or "mcp server", body=""))
    has_hooks = (pdir / "hooks" / "hooks.json").is_file()
    return PackDetail(
        name=str(manifest.get("name", name)),
        description=str(manifest.get("description", "")),
        version=str(manifest.get("version", "")),
        skills=skills,
        commands=commands,
        agents=agents,
        connectors=connectors,
        has_hooks=has_hooks,
    )
