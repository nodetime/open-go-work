"""本地栈纯逻辑(零副作用,可单测):模型清单解析、密钥生成、应用 .env 托管块合并。

只用标准库:新机在 `uv sync` 之前就要能跑 check/setup。
"""
from __future__ import annotations

import re
import secrets
from dataclasses import dataclass
from pathlib import Path

# 应用 .env 中由本脚本接管的区块边界;区块外是用户自留配置,永不覆盖
MANAGED_BEGIN = "# >>> ogw-local 托管区(./ogw setup 生成,勿手改) >>>"
MANAGED_END = "# <<< ogw-local 托管区 <<<"
# 区块外出现同名键会与托管区打架(后者覆盖前者,行为难查),统一注释掉并标注
TAKEN_OVER_PREFIX = "# [ogw-local 已接管] "

SECRET_KEYS = ("LITELLM_MASTER_KEY", "PG_PASSWORD", "OGW_ADMIN_KEY")


@dataclass(frozen=True)
class Requirement:
    """一项前置环境:命令名、最低版本、用途、安装方式。"""

    tool: str
    minimum: tuple[int, ...]
    purpose: str
    install: str


# 前置环境唯一清单:./ogw check 按它逐项检查,仓库根 README「环境要求」逐项对齐
# (test_stack_lib 校验两边不漂移)。Python 不在表里:由 uv 按 MIN_PYTHON 自动提供。
MIN_PYTHON = (3, 12)  # apps/server/pyproject.toml requires-python
REQUIREMENTS: tuple[Requirement, ...] = (
    Requirement("uv", (0, 11), "Python 依赖与解释器管理(自动提供 Python 3.12)",
                "curl -LsSf https://astral.sh/uv/install.sh | sh"),
    # Node 24 是全仓统一基线(前端、CI、open-workd 节点同一个大版本):
    # 节点用类型剥离原生跑 .ts、依赖稳定的 node:sqlite;Vite 8 在 24 上同样满足。
    # 只写大版本 (24,) 以表示「24 及以上」,文档里显示为 24+。
    Requirement("node", (24,), "前端构建、open-workd 节点与 Claude Code 运行时",
                "nvm install 24"),
    Requirement("claude", (2, 1), "智能体执行核心(Claude Code CLI)",
                "npm install -g @anthropic-ai/claude-code"),
    Requirement("git", (2, 0), "项目导入与 git 操作",
                "系统包管理器安装 git"),
)


def parse_version(text: str) -> tuple[int, ...]:
    """取命令输出里第一个形如 1.2 / 1.2.3 的版本号;取不到返回空元组(比较时视为最低)。"""
    match = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", text)
    if not match:
        return ()
    return tuple(int(part) for part in match.groups() if part is not None)


def format_version(version: tuple[int, ...]) -> str:
    return ".".join(str(part) for part in version)


# ---------------------------------------------------------------- 应用托管
SUPERVISOR_CHOICES = ("auto", "systemd", "process")
_SYSTEM_PATH_DIRS = ("/usr/local/bin", "/usr/bin", "/bin")
_PLACEHOLDER = re.compile(r"\{\{([A-Z_]+)\}\}")


def choose_supervisor(requested: str, *, systemd_available: bool) -> str:
    """auto:systemd user 实例可用即装成服务(开机自启、崩溃自拉),否则后台进程。"""
    if requested not in SUPERVISOR_CHOICES:
        raise ConfigError(f"未知托管方式 {requested}(可选:{', '.join(SUPERVISOR_CHOICES)})")
    if requested == "auto":
        return "systemd" if systemd_available else "process"
    if requested == "systemd" and not systemd_available:
        raise ConfigError("本机没有可用的 systemd user 实例(容器 / 未开 systemd 的 WSL):"
                          "改用 --supervisor process,或在 /etc/wsl.conf 的 [boot] 段设 systemd=true")
    return requested


def unit_path_dirs(tool_paths: list[str | None]) -> list[str]:
    """systemd 干净环境的 PATH:各工具实际所在目录(保序去重)+ 系统目录。"""
    dirs: list[str] = []
    for tool in tool_paths:
        if tool and str(Path(tool).parent) not in dirs:
            dirs.append(str(Path(tool).parent))
    return dirs + [d for d in _SYSTEM_PATH_DIRS if d not in dirs]


def render_unit(template: str, values: dict[str, str]) -> str:
    """{{KEY}} 占位替换;有占位没给值即报错(半渲染的 unit 起不来且难排查)。"""
    missing = sorted({key for key in _PLACEHOLDER.findall(template) if key not in values})
    if missing:
        raise ConfigError(f"systemd 模板缺少取值:{', '.join(missing)}")
    return _PLACEHOLDER.sub(lambda m: values[m.group(1)], template)
URL_SCHEMES = ("http://", "https://")


class ConfigError(ValueError):
    """用户配置(models.toml / secrets.env)不合法:信息直接给人看,带定位。"""


@dataclass(frozen=True)
class ModelSpec:
    alias: str
    litellm_model: str
    base_url: str
    api_key: str
    is_default: bool = False
    is_vision: bool = False

    def create_payload(self) -> dict[str, object]:
        """POST /api/models 请求体(字段名对齐 api/schemas.py ModelCreateIn)。"""
        return {
            "alias": self.alias, "litellm_model": self.litellm_model,
            "base_url": self.base_url, "api_key": self.api_key,
            "is_default": self.is_default, "is_vision": self.is_vision,
            "enabled": True, "remark": "ogw-local models.toml",
        }

    def patch_payload(self) -> dict[str, object]:
        """PATCH /api/models/{id}:alias 不可改(ModelPatchIn 显式拒绝),其余全量覆盖。"""
        body = self.create_payload()
        body.pop("alias")
        return body


@dataclass(frozen=True)
class ModelsFile:
    models: list[ModelSpec]
    skipped: list[str]  # api_key 未填而跳过的 alias,提示用


def parse_models(text: str) -> ModelsFile:
    """解析 models.toml;非法即抛 ConfigError(带条目序号与字段名)。"""
    # 函数内导入:tomllib 是 3.11+ 标准库,本模块还要被部署技能脚本用系统 python3(可能 3.8/3.10)import
    import tomllib

    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"models.toml 语法错误:{e}") from e
    raw_items = data.get("model", [])
    if not isinstance(raw_items, list):
        raise ConfigError("models.toml 需用 [[model]] 数组表声明模型")
    models: list[ModelSpec] = []
    skipped: list[str] = []
    for index, item in enumerate(raw_items, start=1):
        spec = _parse_one(index, item)
        if not spec.api_key:
            skipped.append(spec.alias)
            continue
        models.append(spec)
    _check_unique(models)
    return ModelsFile(models=models, skipped=skipped)


def _parse_one(index: int, item: object) -> ModelSpec:
    where = f"models.toml 第 {index} 个 [[model]]"
    if not isinstance(item, dict):
        raise ConfigError(f"{where} 不是表")
    for required in ("alias", "litellm_model", "base_url"):
        value = item.get(required, "")
        if not isinstance(value, str) or not value.strip():
            raise ConfigError(f"{where} 缺少字段 {required}")
    api_key = str(item.get("api_key", "")).strip()
    if api_key.startswith(URL_SCHEMES):
        raise ConfigError(f"{where}({item['alias']})的 api_key 是 URL,是不是填错栏了?")
    base_url = item["base_url"].strip()
    if not base_url.startswith(URL_SCHEMES):
        raise ConfigError(f"{where}({item['alias']})的 base_url 必须以 http(s):// 开头")
    return ModelSpec(
        alias=item["alias"].strip(), litellm_model=item["litellm_model"].strip(),
        base_url=base_url, api_key=api_key,
        is_default=bool(item.get("default", False)), is_vision=bool(item.get("vision", False)),
    )


def _check_unique(models: list[ModelSpec]) -> None:
    aliases = [m.alias for m in models]
    duplicated = sorted({a for a in aliases if aliases.count(a) > 1})
    if duplicated:
        raise ConfigError(f"models.toml alias 重复:{', '.join(duplicated)}")
    for flag, label in (("is_default", "default"), ("is_vision", "vision")):
        owners = [m.alias for m in models if getattr(m, flag)]
        if len(owners) > 1:
            raise ConfigError(f"models.toml 至多一个 {label} = true,现在有:{', '.join(owners)}")


# ---------------------------------------------------------------- 密钥文件
def read_env_file(path: Path) -> dict[str, str]:
    """极简 KEY=VALUE 读取(只服务本脚本自己写的文件,不处理引号转义)。"""
    if not path.exists():
        return {}
    result: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        result[key.strip()] = value.strip()
    return result


def ensure_secrets(existing: dict[str, str]) -> dict[str, str]:
    """补齐缺失密钥、已有的原样保留(幂等:重跑 setup 不换 key,否则网关库对不上)。"""
    merged = dict(existing)
    for key in SECRET_KEYS:
        if not merged.get(key):
            # master key 须 sk- 前缀:litellm 校验格式
            merged[key] = ("sk-" if key == "LITELLM_MASTER_KEY" else "") + secrets.token_hex(24)
    return merged


def render_env_file(values: dict[str, str]) -> str:
    lines = ["# ogw-local 自动生成的本地密钥(gitignore);删掉会导致网关库密码对不上"]
    lines += [f"{k}={v}" for k, v in values.items()]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- 应用 .env
def merge_app_env(current: str, managed: dict[str, str]) -> str:
    """把托管键写进应用 .env 末尾的托管区;区块外同名键注释掉,其余用户配置原样保留。"""
    kept: list[str] = []
    inside = False
    for line in current.splitlines():
        if line.strip() == MANAGED_BEGIN:
            inside = True
            continue
        if line.strip() == MANAGED_END:
            inside = False
            continue
        if inside:
            continue
        kept.append(_take_over_line(line, managed))
    while kept and not kept[-1].strip():
        kept.pop()
    block = [MANAGED_BEGIN, *(f"{k}={v}" for k, v in managed.items()), MANAGED_END]
    head = [*kept, ""] if kept else []
    return "\n".join(head + block) + "\n"


def _take_over_line(line: str, managed: dict[str, str]) -> str:
    stripped = line.strip()
    if stripped.startswith("#") or "=" not in stripped:
        return line
    key = stripped.split("=", 1)[0].strip()
    return f"{TAKEN_OVER_PREFIX}{line}" if key in managed else line


def app_env_defaults(current: str) -> dict[str, str]:
    """区块外缺失时补的可改默认值(登录账号);用户已有的不碰。"""
    present = {
        line.split("=", 1)[0].strip()
        for line in current.splitlines()
        if "=" in line and not line.strip().startswith("#")
    }
    defaults = {"OGW_ADMIN_USER": "admin", "OGW_ADMIN_PASSWORD": "admin1234"}
    return {k: v for k, v in defaults.items() if k not in present}


# ---------------------------------------------------------------- 接管保护 / PATH
# 首次 ./ogw setup 会改写这些键;它们若已由别的方式配好(如线上 ali-prod 手工配置),
# 改写即事故(管理台 key 被换、网关地址与 key 被换)——拦下,显式 --adopt 才接管
GUARDED_KEYS = ("OGW_ADMIN_KEY", "OGW_GATEWAY_KEY", "OGW_GATEWAY_URL")


def foreign_config_keys(env_text: str) -> list[str]:
    """托管区之外、未注释、值非空的受保护键(按 GUARDED_KEYS 顺序)。"""
    found: set[str] = set()
    inside = False
    for line in env_text.splitlines():
        stripped = line.strip()
        if stripped in (MANAGED_BEGIN, MANAGED_END):
            inside = stripped == MANAGED_BEGIN
            continue
        if inside or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = (part.strip() for part in stripped.split("=", 1))
        if key in GUARDED_KEYS and value:
            found.add(key)
    return [key for key in GUARDED_KEYS if key in found]


def prepend_missing_dirs(path_value: str, dirs: list[str]) -> str:
    """把 PATH 里还没有的目录按序前置(新机刚装 nvm/uv 时当前 shell 的 PATH 还没刷新)。"""
    existing = [entry for entry in path_value.split(":") if entry]
    missing: list[str] = []
    for directory in dirs:
        if directory and directory not in existing and directory not in missing:
            missing.append(directory)
    return ":".join(missing + existing)
