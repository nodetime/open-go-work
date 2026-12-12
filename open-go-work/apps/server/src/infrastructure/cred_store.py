"""凭证存取(ADR-005 配置时层):~/.config/open-go-work/credentials.json。

三件凭证的统一家:zhihu_zc0 / zhipu_key / oss_ak / oss_secret。
读取兼容存量散落(zhihu 旧 cookie 文件);写入只进本文件,原子替换。
架构红线:本模块属 infrastructure,经组装根注入上层。"""
from __future__ import annotations

import json
import os
import re
import secrets
from pathlib import Path

from infrastructure.cred_probe_config import normalize_probe_config
from infrastructure.oss_admin import managed_env_path

_KNOWN = {"zhihu_zc0", "zhipu_key", "oss_ak", "oss_secret"}


# 用户手动新建的凭证(简化版 Vault):名称 + 环境变量名 + 值 三位一体,环境变量名即身份。
# 键形如 custom:<ENV_KEY>,显示名等元数据放在同文件的 _custom 段。
_CUSTOM_META = "_custom"
_CUSTOM_PREFIX = "custom:"
_ENV_KEY = re.compile(r"^[A-Z][A-Z0-9_]{1,63}$")
CUSTOM_LABEL_MAX = 30
GENERATED_PREFIX = "CRED_"
# 能劫持进程/解释器行为的变量名一律不收:将来凭证若注入子进程环境,这些名字是现成的提权通道
_RESERVED_ENV = frozenset({
    "PATH", "HOME", "USER", "LOGNAME", "SHELL", "PWD", "OLDPWD", "TMPDIR", "IFS", "ENV",
    "BASH_ENV", "PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP", "NODE_OPTIONS", "NODE_PATH",
    "PERL5LIB", "RUBYLIB", "CLASSPATH", "JAVA_TOOL_OPTIONS",
})
_RESERVED_PREFIXES = ("LD_", "DYLD_", "LC_")


def check_env_key(key: str) -> str:
    """校验用户填写的环境变量名,返回原样;不合法抛 ValueError(消息可直接给用户看)。"""
    if not _ENV_KEY.match(key):
        raise ValueError("环境变量名只能是大写字母、数字、下划线,以字母开头,2~64 个字符")
    if key in _RESERVED_ENV or key.startswith(_RESERVED_PREFIXES):
        raise ValueError(f"{key} 是系统保留的环境变量名,请换一个")
    return key


def _valid_name(name: str) -> bool:
    """已知静态键、langfuse:{项目id}:pk|sk 动态族,或「已手动新建」的 custom:<slug>。"""
    if name in _KNOWN:
        return True
    if name.startswith(_CUSTOM_PREFIX):
        return name[len(_CUSTOM_PREFIX):] in _load().get(_CUSTOM_META, {})
    parts = name.split(":")
    return (len(parts) == 3 and parts[0] == "langfuse"
            and parts[1].isdigit() and parts[2] in ("pk", "sk"))

# 外部同步锚点(测试可覆写;生产指向真实路径)
_SERVER_ENV = Path(__file__).resolve().parents[1].parent / ".env"


def _path() -> Path:
    return Path.home() / ".config" / "open-go-work" / "credentials.json"


def _load() -> dict:
    try:
        return json.loads(_path().read_text(encoding="utf-8"))
    except Exception:
        return {}


def read_credential(name: str) -> str:
    """读凭证;空串=未配置。zhihu 兼容旧 ~/.claude/.zhihu-cookie。"""
    v = _load().get(name, "")
    if v:
        return str(v)
    if name == "zhipu_key":
        try:
            for line in _SERVER_ENV.read_text(encoding="utf-8").splitlines():
                if line.startswith("OGW_ZHIPU_API_KEY="):
                    return line.split("=", 1)[1].strip()
        except Exception:
            pass
        return ""
    if name == "zhihu_zc0":
        legacy = Path.home() / ".claude" / ".zhihu-cookie"
        try:
            return legacy.read_text(encoding="utf-8").strip()
        except Exception:
            return ""
    if name in ("oss_ak", "oss_secret"):
        key = ("OSS_ACCESS_KEY_ID=" if name == "oss_ak"
               else "OSS_SECRET_ACCESS_KEY=")
        try:
            for line in managed_env_path().read_text(encoding="utf-8").splitlines():
                if line.startswith(key):
                    return line.split("=", 1)[1].strip()
        except Exception:
            pass
    return ""


def write_credential(name: str, value: str) -> None:
    """写凭证(空值=清除);仅认已知键与 langfuse 动态族,防 JSON 被塞野字段。"""
    if not _valid_name(name):
        raise KeyError(f"未知凭证:{name}")
    data = _load()
    if value.strip():
        data[name] = value.strip()
    else:
        data.pop(name, None)
    _save(data)
    _sync_external(name, data.get(name, ""))


def _save(data: dict) -> None:
    """原子落盘,出生即 0600。"""
    _path().parent.mkdir(parents=True, exist_ok=True)
    tmp = _path().with_suffix(".tmp")
    # 12-05 审计修复:凭证文件写入从不 chmod,生产实测 0664——知乎登录态/
    # 智谱 key/OSS AK 对同机任意用户可读。安全模式创建后再原子替换
    # (与 litellm.yaml 的 0600 纪律对齐)。
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(data, ensure_ascii=False))
        os.chmod(tmp, 0o600)
    tmp.replace(_path())


def _generate_env_key(label: str, taken: set[str]) -> str:
    """系统生成环境变量名:CRED_ + 显示名里的英文数字部分(大写下划线);
    纯中文等没有 ASCII 的退化为随机 6 位;重名自动加序号(_2、_3…),生成永不失败。"""
    core = re.sub(r"[^A-Z0-9]+", "_", label.upper()).strip("_")[:40].strip("_")
    suffix = core or secrets.token_hex(3).upper()
    base = f"{GENERATED_PREFIX}{suffix}"
    candidate, n = base, 2
    while candidate in taken:
        candidate = f"{base}_{n}"
        n += 1
    return candidate


def list_custom() -> list[dict]:
    """手动新建的凭证清单(仅名称与显示名,值要另读)。"""
    meta = _load().get(_CUSTOM_META, {})
    return [{"name": f"{_CUSTOM_PREFIX}{key}", "label": str(info.get("label", key)),
             "env_key": key, "probe": info.get("probe")}
            for key, info in meta.items()]


def create_custom(
    label: str, env_key: str | None, value: str, probe: dict | None = None,
) -> str:
    """手动新建凭证,返回键名 custom:<ENV_KEY>。

    env_key 留空则系统生成(CRED_ 开头,重名自动加序号);自己填的必须合法且未被占用,
    重名抛 FileExistsError。显示名 1~30 字符、值非空。"""
    label, value = label.strip(), value.strip()
    if not label or len(label) > CUSTOM_LABEL_MAX:
        raise ValueError(f"名称需 1~{CUSTOM_LABEL_MAX} 个字符")
    if not value:
        raise ValueError("值不能为空")
    if probe is not None:
        probe = normalize_probe_config(probe)
    data = _load()
    meta = data.setdefault(_CUSTOM_META, {})
    typed = (env_key or "").strip()
    if typed:
        key = check_env_key(typed)
        if key in meta:
            raise FileExistsError(f"环境变量名已被占用:{key}")
    else:
        key = _generate_env_key(label, set(meta))
    meta[key] = {"label": label}
    if probe is not None:
        meta[key]["probe"] = probe  # 已在上面校验规整:失败在落盘前抛出,不留半截条目
    data[f"{_CUSTOM_PREFIX}{key}"] = value
    _save(data)
    return f"{_CUSTOM_PREFIX}{key}"


def resolve_env(env_key: str, default: str = "") -> str:
    """统一取值入口:凭证中心(自定义凭证) > 进程环境变量 > 默认值。

    凭证中心优先——它是管理员有意为之、可随时改且无需重启的配置;删除后自然回落到进程环境变量。
    只认合法环境变量名,不会把内置键(zhipu_key 等)当环境变量解析。"""
    if _ENV_KEY.match(env_key):
        value = _load().get(f"{_CUSTOM_PREFIX}{env_key}", "")
        if value:
            return str(value)
    return os.environ.get(env_key) or default


def get_custom_probe(name: str) -> dict | None:
    """自定义凭证的测活配置;没配置或不是自定义返回 None。"""
    if not name.startswith(_CUSTOM_PREFIX):
        return None
    info = _load().get(_CUSTOM_META, {}).get(name[len(_CUSTOM_PREFIX):], {})
    probe = info.get("probe")
    return dict(probe) if probe else None


def set_custom_probe(name: str, probe: dict | None) -> bool:
    """设置/清除(None)测活配置。仅自定义凭证;内置凭证有专属探针,不接受覆盖。"""
    if not name.startswith(_CUSTOM_PREFIX):
        return False
    slug = name[len(_CUSTOM_PREFIX):]
    data = _load()
    info = data.get(_CUSTOM_META, {}).get(slug)
    if info is None:
        return False
    if probe is None:
        info.pop("probe", None)
    else:
        info["probe"] = normalize_probe_config(probe)
    _save(data)
    return True


def delete_custom(name: str) -> bool:
    """删除手动新建的凭证(值+元数据)。内置凭证与不存在的返回 False:内置只能更换,不能删。"""
    if not name.startswith(_CUSTOM_PREFIX):
        return False
    slug = name[len(_CUSTOM_PREFIX):]
    data = _load()
    if slug not in data.get(_CUSTOM_META, {}):
        return False
    data[_CUSTOM_META].pop(slug)
    data.pop(name, None)
    _save(data)
    return True


def _sync_external(name: str, value: str) -> None:
    """轮换闭环:zhipu 同步 server .env(需重启生效,由 API 层提示);
    oss_ak/secret 成对写 OSS 托管 env(~/.config/oss-share/env,全平台唯一配置源)。"""
    if name in ("oss_ak", "oss_secret"):
        _sync_oss_share()
        return
    if name != "zhipu_key" or not value:
        return
    try:
        lines = _SERVER_ENV.read_text(encoding="utf-8").splitlines()
    except Exception:
        lines = []
    hit = False
    for i, line in enumerate(lines):
        if line.startswith("OGW_ZHIPU_API_KEY="):
            lines[i] = f"OGW_ZHIPU_API_KEY={value}"
            hit = True
    if not hit:
        lines.append(f"OGW_ZHIPU_API_KEY={value}")
    _SERVER_ENV.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _sync_oss_share() -> None:
    """把 credentials.json 的 oss_ak/oss_secret 透写进 OSS 托管 env(保留 bucket/endpoint)。

    此前写 skill 目录内 scripts/.env,而实际生效的是托管 env(OSS_SHARE_ENV 显式指向):
    轮换 AK 后分享仍用旧 key。目标文件缺失或缺键时追加,不能写出空文件。
    """
    data = _load()
    ak, sk = data.get("oss_ak", ""), data.get("oss_secret", "")
    if not ak or not sk:
        return  # 不成对不动,防半截覆盖
    envp = managed_env_path()
    try:
        lines = envp.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        lines = []
    wanted = {"OSS_ACCESS_KEY_ID": ak, "OSS_SECRET_ACCESS_KEY": sk}
    out = []
    for line in lines:
        key = line.split("=", 1)[0]
        out.append(f"{key}={wanted.pop(key)}" if key in wanted else line)
    out += [f"{key}={value}" for key, value in wanted.items()]
    envp.parent.mkdir(parents=True, exist_ok=True)
    tmp = envp.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)  # 出生即 600
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write("\n".join(out) + "\n")
    tmp.replace(envp)


def mask(v: str) -> str:
    """掩码:空=空串;≤10 全星;长值留头 4 尾 4。"""
    if not v:
        return ""
    if len(v) <= 10:
        return "*" * len(v)
    return f"{v[:4]}****{v[-4:]}"


class CredStore:
    """鸭子类型门面(供路由/服务层组装注入,测试也可直接用模块函数)。"""

    def read(self, name: str) -> str:
        return read_credential(name)

    def write(self, name: str, value: str) -> None:
        write_credential(name, value)

    @staticmethod
    def masked(name: str) -> str:
        return mask(read_credential(name))
