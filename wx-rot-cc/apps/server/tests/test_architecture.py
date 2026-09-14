"""架构健身测试:分层依赖方向的 CI 红线(平铺布局下用 AST 自检,替代 import-linter)。

规则(与 DDD 报告一致):
  1. 依赖只允许由外向内: api(0) -> application(1) -> domain(2)
  2. infrastructure 只被组装根(src/main.py)看见(依赖倒置)
  3. domain 是纯 Python:不 import config / infrastructure / 任何层
"""
import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
DEPTH = {"api": 0, "application": 1, "domain": 2}
LOCAL = {"api", "application", "domain", "infrastructure", "config"}


def local_imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            top = node.module.split(".")[0]
            if top in LOCAL:
                found.add(top)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".")[0]
                if top in LOCAL:
                    found.add(top)
    return found


def layer_files(layer: str) -> list[Path]:
    return sorted((SRC / layer).rglob("*.py"))


def test_依赖方向由外向内():
    violations = []
    for layer, depth in DEPTH.items():
        for f in layer_files(layer):
            for dep in local_imports(f):
                if dep in DEPTH and DEPTH[dep] < depth:
                    violations.append(f"{layer}/{f.name} -> {dep}")
    assert not violations, f"分层违规: {violations}"


def test_上层不得触碰infrastructure():
    violations = []
    for layer in DEPTH:
        for f in layer_files(layer):
            if "infrastructure" in local_imports(f):
                violations.append(f"{layer}/{f.name}")
    assert not violations, f"越界访问 infrastructure: {violations}"


def test_领域层是纯Python_不碰配置与基础设施():
    violations = [f.name for f in layer_files("domain") if local_imports(f) & {"config"}]
    assert not violations, f"domain 引入了配置依赖: {violations}"
