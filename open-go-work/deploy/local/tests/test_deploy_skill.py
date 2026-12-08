"""部署技能防漂移:版本表、引用的部署脚本与 ./ogw 子命令都必须和代码一致;只此一份、不绑机器。

技能位置:仓库根 .claude/skills/open-go-work-deploy/(仓库级技能)。
这些断言就是技能「变动性」里的自动守护部分:改了来源而没改技能,这里会红。
"""
from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

LOCAL = Path(__file__).resolve().parents[1]
DEPLOY = LOCAL.parent
PROJECT = DEPLOY.parent
REPO = PROJECT.parent
SKILL_DIR = REPO / ".claude" / "skills" / "open-go-work-deploy"
SKILL = SKILL_DIR / "SKILL.md"
PACK_SKILLS = PROJECT / "apps" / "server" / "packs" / "platform" / "skills"
RUNNER = PROJECT / "apps" / "server" / "src" / "infrastructure" / "claude_runner.py"
ROOT_SANDBOX_LOG = "服务以 root 运行"  # runbook 让人按这行启动日志判断 root 放行是否生效
# 某台机器的事实不进技能(命令里现场探测):线上用户主目录、线上公网 IP、写死的 Python 小版本
_MACHINE_BOUND = ("/home/admin", "8.218.79.152", "python3.12", ".local/lib/python")

sys.path.insert(0, str(LOCAL))
from stack_lib import MIN_PYTHON, REQUIREMENTS, format_version  # noqa: E402


def _skill_text() -> str:
    return "\n".join(p.read_text(encoding="utf-8") for p in sorted(SKILL_DIR.rglob("*.md")))


def _ogw_subcommands() -> set[str]:
    """ogw.main 里 handlers 字典的键 = 全部子命令(ast 读取,不执行 ogw)。"""
    tree = ast.parse((LOCAL / "ogw.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if (isinstance(node, ast.Assign) and isinstance(node.value, ast.Dict)
                and any(isinstance(t, ast.Name) and t.id == "handlers" for t in node.targets)):
            return {k.value for k in node.value.keys if isinstance(k, ast.Constant)}
    return set()


def test_should_keep_version_table_in_sync_with_requirements() -> None:
    text = SKILL.read_text(encoding="utf-8")
    assert f"{format_version(MIN_PYTHON)}+" in text
    for req in REQUIREMENTS:
        assert f"{format_version(req.minimum)}+" in text, req.tool
        assert req.install in text, req.tool


def test_should_reference_only_existing_deploy_scripts() -> None:
    scripts = set(re.findall(r"deploy/([a-z_]+\.py)", _skill_text()))
    assert scripts, "技能里应引用部署脚本"
    missing = sorted(s for s in scripts if not (DEPLOY / s).is_file())
    assert not missing, missing


def test_should_reference_only_existing_ogw_subcommands() -> None:
    used = set(re.findall(r"\./ogw ([a-z]+)", _skill_text()))
    known = _ogw_subcommands()
    assert known and used, (known, used)
    assert used <= known, sorted(used - known)


def test_should_keep_single_copy_when_locating_skill() -> None:
    """部署技能只此一份:平台插件包里不得再出现第二份(两份必漂移)。"""
    assert SKILL.is_file()
    assert not (PACK_SKILLS / "open-go-work-deploy").exists()


def test_should_not_bind_any_machine_when_describing_deploy() -> None:
    text = _skill_text()
    hits = [pattern for pattern in _MACHINE_BOUND if pattern in text]
    assert not hits, hits


# ---- 变动性守护:技能「变动性」表里声称有单测守护的条目,在这里逐条兑现 ----
def _const(path: Path, pattern: str) -> str:
    match = re.search(pattern, path.read_text(encoding="utf-8"))
    assert match, f"{path.name} 里找不到 {pattern}"
    return match.group(1)


def test_should_name_real_unit_and_default_ports_when_describing_topology() -> None:
    unit = _const(LOCAL / "supervisor.py", r'^UNIT_NAME = "([^"]+)"$'.replace("^", "(?m)^", 1))
    app_port = _const(LOCAL / "shell.py", r'"OGW_LOCAL_APP_PORT", "(\d+)"')
    gw_port = _const(LOCAL / "ogw.py", r'"OGW_LOCAL_GW_PORT", "(\d+)"')
    text = SKILL.read_text(encoding="utf-8")
    assert f"unit 名 `{unit}`" in text
    assert f"端口 {app_port} / {gw_port}" in text


def test_should_reference_every_platform_pack_by_path() -> None:
    tree = ast.parse(RUNNER.read_text(encoding="utf-8"))
    packs = next(ast.literal_eval(n.value) for n in ast.walk(tree)
                 if isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name)
                 and n.target.id == "PLATFORM_PACKS" and n.value is not None)
    text = _skill_text()
    assert all(f"packs/{name}" in text for name in packs), packs


def test_should_keep_secondary_node_copies_in_sync_with_requirements() -> None:
    """deps.py 的 nvm 安装与 CI 的 node-version 是 Node 最低版本的两份副本,大版本必须一致。"""
    major = next(r.minimum[0] for r in REQUIREMENTS if r.tool == "node")
    assert f"nvm install {major}" in (DEPLOY / "deps.py").read_text(encoding="utf-8")
    ci = (REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert f"node-version: {major}" in ci


def test_should_invoke_every_bundled_script_through_python3() -> None:
    """技能里提到的脚本都存在且经 python3 调用;脚本目录里的每个入口脚本在技能里都有出处。"""
    text = SKILL.read_text(encoding="utf-8")
    used = set(re.findall(r"python3 \.claude/skills/open-go-work-deploy/scripts/([a-z_]+\.py)", text))
    entries = {p.name for p in (SKILL_DIR / "scripts").glob("*.py") if p.name != "skill_common.py"}
    assert used == entries, (sorted(used), sorted(entries))


def test_should_describe_root_sandbox_env_when_runner_injects_it() -> None:
    """runbook 按变量名与启动日志排查 root 放行(CC 侧判定会随升级变):两者必须仍是代码真值。"""
    source = RUNNER.read_text(encoding="utf-8")
    env = next(ast.literal_eval(n.value) for n in ast.walk(ast.parse(source))
               if isinstance(n, ast.Assign)
               and any(isinstance(t, ast.Name) and t.id == "_ROOT_SANDBOX_ENV" for t in n.targets))
    text = _skill_text()
    assert all(f"{key}={value}" in text for key, value in env.items()), env
    assert ROOT_SANDBOX_LOG in source and ROOT_SANDBOX_LOG in text
