"""架构健身测试:分层依赖方向的 CI 红线(平铺布局下用 AST 自检,替代 import-linter)。

规则(与 DDD 报告一致;2026-11-23 扩展盖住 modules/* 域容器):
  1. 依赖只允许由外向内: api(0) -> application(1) -> domain(2)
  2. infrastructure 只被组装根(src/main.py)看见(依赖倒置)
  3. domain 是纯 Python:不 import config / infrastructure / 任何层
  4. 域内四层同向: modules/<域>/api -> application -> domain <- infrastructure
  5. 域外只走门面: 顶层与别域 import modules.<域> 时深度 ≤1(即只 import
     门面模块本身),禁止深穿 modules.<域>.<层>;顶层 infrastructure
     例外——允许直达域 infrastructure 与 domain(适配器互借与共享内核),
     但禁 import 域 application/api
  6. 域内 domain 是纯 Python:不碰 config / 顶层 infrastructure / mcp SDK
"""
import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
DEPTH = {"api": 0, "application": 1, "domain": 2}
LOCAL = {"api", "application", "domain", "infrastructure", "config"}
MODULES = SRC / "modules"
DOMAIN_LAYERS = ("api", "application", "domain", "infrastructure")
DOMAIN_LAYER_DEPTH = {"api": 0, "application": 1, "domain": 2, "infrastructure": None}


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


def all_imports(path: Path) -> list[str]:
    """全部 from/import 的完整模块路径(AST 双形态归一)。"""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    mods: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            mods.append(node.module)
        elif isinstance(node, ast.Import):
            mods.extend(a.name for a in node.names)
    return mods


def layer_files(layer: str) -> list[Path]:
    return sorted((SRC / layer).rglob("*.py"))


def domain_names() -> list[str]:
    return sorted(p.name for p in MODULES.iterdir() if p.is_dir()
                  and not p.name.startswith(("_", ".")))


def domain_layer_files(domain: str, layer: str) -> list[Path]:
    return sorted((MODULES / domain / layer).rglob("*.py"))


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


# ---------------------------------------------------------------- 域容器红线
def _domain_of(mod: str) -> tuple[str, list[str]] | None:
    """modules.<域>.<余段> → (域, 余段);门面 modules.<域> → (域, [])。"""
    parts = mod.split(".")
    if len(parts) < 2 or parts[0] != "modules":
        return None
    return parts[1], parts[2:]


def test_域内四层依赖同向():
    """规则4:域内 api→application→domain←infrastructure(层内 import 的
    同域余段首节须满足深度约束;infrastructure 深度最内,只出不进)。"""
    # infrastructure 与 api 同为外侧(深度 0):infra 实现域端口/产域对象,
    # 向内依赖合法;被更深层反向依赖才是违规
    depth = {"api": 0, "infrastructure": 0, "application": 1, "domain": 2}
    violations = []
    for d in domain_names():
        for layer in DOMAIN_LAYERS:
            for f in domain_layer_files(d, layer):
                for mod in all_imports(f):
                    hit = _domain_of(mod)
                    if not hit:
                        continue
                    tgt_domain, rest = hit
                    if tgt_domain != d or not rest:
                        continue  # 同域门面/别域由规则5管
                    tgt_layer = rest[0]
                    if tgt_layer not in depth:
                        continue  # 层内子模块(domain.site 等)不越层判定
                    if depth[tgt_layer] < depth[layer]:
                        violations.append(f"modules/{d}/{layer}/{f.name} -> {mod}")
    assert not violations, f"域内分层违规: {violations}"


def test_域外只走门面不深穿():
    """规则5:顶层与别域对 modules.<域> 的 import 深度 ≤1;
    顶层 infrastructure 例外(允许域 infra/domain,禁域 application/api)。"""
    violations = []
    for f in SRC.rglob("*.py"):
        rel = f.relative_to(SRC)
        if "兼容 shim" in f.read_text(encoding="utf-8")[:400]:
            continue  # shim 的职责就是深穿转发(下个版本删除)
        parts = rel.parts
        in_modules = parts[0] == "modules" if parts else False
        top_layer = parts[0] if not in_modules else None
        for mod in all_imports(f):
            hit = _domain_of(mod)
            if not hit:
                continue
            tgt_domain, rest = hit
            # 别域访问:只许门面
            if in_modules and parts[1] != tgt_domain:
                if rest:
                    violations.append(f"{rel} 深穿别域: {mod}")
                continue
            if in_modules:
                continue  # 同域由规则4管
            # 顶层访问域
            if top_layer == "infrastructure":
                if rest and rest[0] in ("application", "api"):
                    violations.append(f"{rel} infra 深穿域应用层: {mod}")
                continue
            if rest:
                violations.append(f"{rel} 深穿域: {mod}")
    assert not violations, f"域深穿违规: {violations}"


def test_域内domain是纯Python():
    """规则6:域内 domain 层零框架/零配置/零基础设施(纯 dataclass 与协议)。"""
    banned = {"config", "infrastructure", "application", "api",
              "fastapi", "httpx", "sqlalchemy", "mcp"}
    violations = []
    for d in domain_names():
        for f in domain_layer_files(d, "domain"):
            for mod in all_imports(f):
                top = mod.split(".")[0]
                if top in banned or mod.startswith(f"modules.{d}."):
                    if mod.startswith(f"modules.{d}.domain"):
                        continue  # 层内自引合法
                    violations.append(f"modules/{d}/domain/{f.name} -> {mod}")
    assert not violations, f"域内 domain 不纯: {violations}"
