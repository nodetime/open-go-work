"""领域规则:模型解析(纯函数,零 IO)。

优先级(spec §5.1):
  1) 带附件且有启用的视觉条目,且(未选会话模型 或 所选非视觉)→ 视觉条目
  2) 会话覆盖(存在且启用)
  3) 全局默认条目
无任何启用条目时沿用 env 直连(存量行为零变化)。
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
    id: int = 0  # 目录行号:store 读取时回填,API 层据此定位 PATCH/DELETE;0 = 未入库


@dataclass(frozen=True, slots=True)
class ModelChoice:
    """一次模型解析的产出:alias 即 --model 值;via_gateway 标记走哪条通道。

    via_gateway=True → alias 是网关别名,runner 须绑网关 env(网关 off 才降级);
    via_gateway=False → alias 是 env 直连模型,runner 传 --model 但不绑网关
    (存量零变化路径)。两通道分开,env 视觉路由不会误入网关降级链而静默失效。
    """

    alias: str | None
    via_gateway: bool


def resolve_model(
    entries: Sequence[ModelEntry],
    *,
    session_alias: str | None,
    has_attachments: bool,
    env_default: str = "",
    env_vision: str = "",
) -> ModelChoice:
    enabled = [e for e in entries if e.enabled]
    if not enabled:  # 网关体系未启用:env 直连(存量路径)
        if has_attachments and env_vision:
            return ModelChoice(env_vision, via_gateway=False)
        return ModelChoice(env_default or None, via_gateway=False)
    vision = next((e for e in enabled if e.is_vision), None)  # 目录顺序首个,免哈希序
    default = next((e for e in enabled if e.is_default), None)
    chosen = session_alias if session_alias in {e.alias for e in enabled} else None
    if has_attachments and vision is not None and chosen != vision.alias:
        return ModelChoice(vision.alias, via_gateway=True)  # 附件安全网
    return ModelChoice(
        chosen or (default.alias if default else None), via_gateway=True
    )
