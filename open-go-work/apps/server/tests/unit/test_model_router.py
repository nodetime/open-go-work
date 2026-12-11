"""模型解析纯函数:规则表驱动(spec §5.1)+ env 值回退。

返回 ModelChoice:alias 即 --model 值,一律按网关别名处理(ADR-014 D2:
direct_model 直连通道已删,网关不可用由 runner 抛 GatewayUnavailableError)。
"""
from domain.model_router import ModelChoice, ModelEntry, resolve_model


def E(alias: str, **kw: object) -> ModelEntry:
    return ModelEntry(alias=alias, litellm_model=f"openai/{alias}", **kw)  # type: ignore[arg-type]


def test_无启用条目_回退env值_同按网关别名():
    assert resolve_model([], session_alias="x", has_attachments=False,
                         env_default="glm-5.3") == ModelChoice("glm-5.3")
    assert resolve_model([], session_alias=None, has_attachments=True,
                         env_vision="glm-5.3-flash") == ModelChoice("glm-5.3-flash")
    assert resolve_model([], session_alias=None, has_attachments=False) == ModelChoice(None)


def test_会话覆盖优先于全局默认():
    entries = [E("m-default", is_default=True), E("m-fast")]
    assert resolve_model(entries, session_alias="m-fast",
                         has_attachments=False) == ModelChoice("m-fast")
    assert resolve_model(entries, session_alias=None,
                         has_attachments=False) == ModelChoice("m-default")


def test_会话覆盖指向已停用或已删条目_视若无覆盖():
    entries = [E("m-off", enabled=False), E("m-default", is_default=True)]
    assert resolve_model(entries, session_alias="m-off",
                         has_attachments=False) == ModelChoice("m-default")
    assert resolve_model(entries, session_alias="ghost",
                         has_attachments=False) == ModelChoice("m-default")


def test_带附件且会话未选_走视觉条目():
    entries = [E("m-default", is_default=True), E("m-eye", is_vision=True)]
    assert resolve_model(entries, session_alias=None,
                         has_attachments=True) == ModelChoice("m-eye")


def test_带附件且会话已选视觉模型_不再切换():
    entries = [E("m-eye", is_vision=True), E("m-eye2", is_vision=True)]
    assert resolve_model(entries, session_alias="m-eye",
                         has_attachments=True) == ModelChoice("m-eye")


def test_带附件且会话选了非视觉_安全网覆盖():
    entries = [E("m-fast"), E("m-eye", is_vision=True)]
    assert resolve_model(entries, session_alias="m-fast",
                         has_attachments=True) == ModelChoice("m-eye")


def test_多视觉条目_取目录顺序首个_不受哈希序影响():
    entries = [E("m-eye-b", is_vision=True), E("m-eye-a", is_vision=True)]
    assert resolve_model(entries, session_alias=None,
                         has_attachments=True) == ModelChoice("m-eye-b")


def test_带附件但无视觉条目_维持会话覆盖():
    entries = [E("m-fast")]
    assert resolve_model(entries, session_alias="m-fast",
                         has_attachments=True) == ModelChoice("m-fast")


def test_有条目但无默认且无覆盖_返回None():
    entries = [E("m-fast")]
    assert resolve_model(entries, session_alias=None,
                         has_attachments=False) == ModelChoice(None)


# ---------------------------------------------------------------- 订阅模式模型(CC 自带别名)
def test_should_accept_only_cc_builtin_aliases_when_resolving_subscription_model() -> None:
    from domain.model_router import SUBSCRIPTION_MODELS, subscription_model

    assert SUBSCRIPTION_MODELS == ("opus", "sonnet", "haiku")
    assert subscription_model("opus") == "opus"
    assert subscription_model("glm-5") is None  # 网关别名对订阅账号无意义
    assert subscription_model("") is None
    assert subscription_model(None) is None


def test_should_apply_session_alias_by_machine_model_source() -> None:
    from domain.model_router import effective_session_model

    enabled = {"glm-5", "kimi"}

    def pick(alias: str | None, source: str | None, default: str | None) -> str | None:
        return effective_session_model(
            alias, enabled_aliases=enabled, node_model_source=source, default=default)

    # 服务器/网关机器:沿用目录内启用别名
    assert pick("kimi", None, "glm-5") == "kimi"
    assert pick("opus", "gateway", "glm-5") == "glm-5"
    # 订阅机器:只认 CC 别名;网关别名回落默认
    assert pick("opus", "subscription", None) == "opus"
    assert pick("kimi", "subscription", None) is None
    # 未选会话模型:一律默认
    assert pick(None, "subscription", "x") == "x"
