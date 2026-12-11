"""领域规则:模型解析(纯函数,零 IO)。

优先级(spec §5.1):
  1) 带附件且有启用的视觉条目,且(未选会话模型 或 所选非视觉)→ 视觉条目
  2) 会话覆盖(存在且启用)
  3) 全局默认条目
无任何启用条目时沿用 env 值(ADR-014:一律按网关别名处理——env 值须在
网关侧有同名 model,直连通道已砍)。
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ModelEntry:
    """模型目录条目:alias 即 --model 值与 litellm model_name。"""

    alias: str
    litellm_model: str
    is_default: bool = False
    is_vision: bool = False
    enabled: bool = True
    base_url: str = ""
    api_key: str = ""
    remark: str = ""
    context_window: int = 0  # 上下文窗口(token):0 = 未设定(水位环按模型名自动映射)
    id: int = 0  # 目录行号:store 读取时回填,API 层据此定位 PATCH/DELETE;0 = 未入库


@dataclass(frozen=True, slots=True)
class ModelChoice:
    """一次模型解析的产出:alias 即 --model 值,一律按网关别名处理(ADR-014
    D2:direct_model 直连通道已删,单通道强制,网关不可用由 runner 快速失败)。"""

    alias: str | None


def resolve_model(
    entries: Sequence[ModelEntry],
    *,
    session_alias: str | None,
    has_attachments: bool,
    env_default: str = "",
    env_vision: str = "",
) -> ModelChoice:
    enabled = [e for e in entries if e.enabled]
    if not enabled:  # 网关体系未启用:沿用 env 值(同样按网关别名传)
        if has_attachments and env_vision:
            return ModelChoice(env_vision)
        return ModelChoice(env_default or None)
    vision = next((e for e in enabled if e.is_vision), None)  # 目录顺序首个,免哈希序
    default = next((e for e in enabled if e.is_default), None)
    chosen = session_alias if session_alias in {e.alias for e in enabled} else None
    if has_attachments and vision is not None and chosen != vision.alias:
        return ModelChoice(vision.alias)  # 附件安全网
    return ModelChoice(chosen or (default.alias if default else None))


def session_model_alias(
    entries: Sequence[ModelEntry], *, session_alias: str | None,
    env_default: str = "", env_vision: str = "",
    has_attachments: bool = False,
) -> str | None:
    """会话级模型解析的共用包装:主对话轮、compact、/plan、定时任务等
    次级调用一律经此取别名(ADR-014 D1:解析单点,不复制第三份逻辑;
    次级调用默认无附件)。"""
    return resolve_model(
        entries, session_alias=session_alias, has_attachments=has_attachments,
        env_default=env_default, env_vision=env_vision).alias


# 订阅模式(节点用自己登录的 CC 账号)只认 CC 自带的模型别名:网关别名对订阅账号无意义,
# 透传会让 CC 报未知模型。固定白名单而非探测:CC 的别名由 CC 自己解析到账号可用的最新版本。
SUBSCRIPTION_MODELS: tuple[str, ...] = ("opus", "sonnet", "haiku")


def subscription_model(alias: str | None) -> str | None:
    """订阅机器上的会话模型:白名单内才生效,否则 None(不带 --model,用账号默认)。"""
    return alias if alias in SUBSCRIPTION_MODELS else None


def effective_session_model(
    session_alias: str | None,
    *,
    enabled_aliases: set[str],
    node_model_source: str | None,
    default: str | None,
) -> str | None:
    """会话模型落到哪个 --model:按归属机器的模型来源决定别名空间。

    订阅机器认 CC 自带别名,其余(服务器/网关机器)认模型目录内启用的网关别名;
    不在对应空间内的会话别名静默回落默认(项目换机器或来源后旧别名不会炸)。"""
    if not session_alias:
        return default
    if node_model_source == "subscription":
        return subscription_model(session_alias) or default
    return session_alias if session_alias in enabled_aliases else default
