"""模型解析纯函数:规则表驱动(spec §5.1)+ env 直连回退。"""
from domain.model_router import ModelEntry, resolve_model


def E(alias: str, **kw: object) -> ModelEntry:
    return ModelEntry(alias=alias, litellm_model=f"openai/{alias}", **kw)  # type: ignore[arg-type]


def test_无启用条目_回退env直连_存量零变化():
    assert resolve_model([], session_alias="x", has_attachments=False,
                         env_default="glm-5.3") == "glm-5.3"
    assert resolve_model([], session_alias=None, has_attachments=True,
                         env_vision="glm-5.3-flash") == "glm-5.3-flash"
    assert resolve_model([], session_alias=None, has_attachments=False) is None


def test_会话覆盖优先于全局默认():
    entries = [E("m-default", is_default=True), E("m-fast")]
    assert resolve_model(entries, session_alias="m-fast", has_attachments=False) == "m-fast"
    assert resolve_model(entries, session_alias=None, has_attachments=False) == "m-default"


def test_会话覆盖指向已停用或已删条目_视若无覆盖():
    entries = [E("m-off", enabled=False), E("m-default", is_default=True)]
    assert resolve_model(entries, session_alias="m-off", has_attachments=False) == "m-default"
    assert resolve_model(entries, session_alias="ghost", has_attachments=False) == "m-default"


def test_带附件且会话未选_走视觉条目():
    entries = [E("m-default", is_default=True), E("m-eye", is_vision=True)]
    assert resolve_model(entries, session_alias=None, has_attachments=True) == "m-eye"


def test_带附件且会话已选视觉模型_不再切换():
    entries = [E("m-eye", is_vision=True), E("m-eye2", is_vision=True)]
    assert resolve_model(entries, session_alias="m-eye", has_attachments=True) == "m-eye"


def test_带附件且会话选了非视觉_安全网覆盖():
    entries = [E("m-fast"), E("m-eye", is_vision=True)]
    assert resolve_model(entries, session_alias="m-fast", has_attachments=True) == "m-eye"


def test_多视觉条目_取目录顺序首个_不受哈希序影响():
    entries = [E("m-eye-b", is_vision=True), E("m-eye-a", is_vision=True)]
    assert resolve_model(entries, session_alias=None, has_attachments=True) == "m-eye-b"


def test_带附件但无视觉条目_维持会话覆盖():
    entries = [E("m-fast")]
    assert resolve_model(entries, session_alias="m-fast", has_attachments=True) == "m-fast"


def test_有条目但无默认且无覆盖_返回None():
    entries = [E("m-fast")]
    assert resolve_model(entries, session_alias=None, has_attachments=False) is None
