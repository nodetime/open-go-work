"""凭证存取(ADR-005 配置时层):~/.config/open-go-work/credentials.json。

三件凭证的统一家:zhihu_zc0 / zhipu_key / oss_ak / oss_secret。
读取兼容存量散落(zhihu 旧 cookie 文件);写入只进本文件,原子替换。
架构红线:本模块属 infrastructure,经组装根注入上层。"""
from __future__ import annotations

import json
import os
from pathlib import Path

from infrastructure.oss_admin import managed_env_path

_KNOWN = {"zhihu_zc0", "zhipu_key", "oss_ak", "oss_secret"}


def _valid_name(name: str) -> bool:
    """已知静态键,或 langfuse:{项目id}:pk|sk 动态族(项目级观测密钥)。"""
    if name in _KNOWN:
        return True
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
    _path().parent.mkdir(parents=True, exist_ok=True)
    tmp = _path().with_suffix(".tmp")
    # 12-05 审计修复:凭证文件写入从不 chmod,生产实测 0664——知乎登录态/
    # 智谱 key/OSS AK 对同机任意用户可读。安全模式创建后再原子替换
    # (与 litellm.yaml 的 0600 纪律对齐)。
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(data, ensure_ascii=False))
        os.chmod(tmp, 0o600)
    tmp.replace(_path())
    _sync_external(name, data.get(name, ""))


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
