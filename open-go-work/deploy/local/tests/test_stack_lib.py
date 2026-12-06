"""stack_lib 纯逻辑单测。运行:
cd apps/server && uv run pytest ../../deploy/local/tests -c /dev/null
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from stack_lib import (
    MANAGED_BEGIN,
    MANAGED_END,
    TAKEN_OVER_PREFIX,
    ConfigError,
    app_env_defaults,
    ensure_secrets,
    merge_app_env,
    parse_models,
)

VALID = """
[[model]]
alias = "glm-5.4"
litellm_model = "anthropic/glm-5.4"
base_url = "https://open.bigmodel.cn/api/anthropic"
api_key = "k1"
default = true
"""


def test_should_parse_model_when_fields_complete() -> None:
    parsed = parse_models(VALID)
    assert [m.alias for m in parsed.models] == ["glm-5.4"]
    assert parsed.models[0].is_default is True


def test_should_skip_model_when_api_key_empty() -> None:
    parsed = parse_models(VALID.replace('"k1"', '""'))
    assert parsed.models == [] and parsed.skipped == ["glm-5.4"]


def test_should_reject_when_api_key_is_url() -> None:
    with pytest.raises(ConfigError, match="URL"):
        parse_models(VALID.replace('"k1"', '"https://x"'))


def test_should_reject_when_required_field_missing() -> None:
    with pytest.raises(ConfigError, match="base_url"):
        parse_models(VALID.replace('base_url = "https://open.bigmodel.cn/api/anthropic"', ""))


def test_should_reject_when_two_defaults() -> None:
    with pytest.raises(ConfigError, match="default"):
        parse_models(VALID + VALID.replace("glm-5.4", "glm-x"))


def test_should_reject_when_alias_duplicated() -> None:
    with pytest.raises(ConfigError, match="重复"):
        parse_models(VALID + VALID.replace("default = true", ""))


def test_should_keep_existing_secrets_when_rerun() -> None:
    first = ensure_secrets({})
    assert first["LITELLM_MASTER_KEY"].startswith("sk-")
    assert ensure_secrets(first) == first


def test_should_comment_out_conflicting_key_when_outside_managed_block() -> None:
    merged = merge_app_env("OGW_GATEWAY_MODE=local\nOGW_X=1\n", {"OGW_GATEWAY_MODE": "external"})
    assert f"{TAKEN_OVER_PREFIX}OGW_GATEWAY_MODE=local" in merged
    assert "OGW_X=1" in merged
    assert merged.rstrip().endswith(MANAGED_END)


def test_should_replace_managed_block_when_merged_twice() -> None:
    once = merge_app_env("OGW_X=1\n", {"OGW_GATEWAY_KEY": "a"})
    twice = merge_app_env(once, {"OGW_GATEWAY_KEY": "b"})
    assert twice.count(MANAGED_BEGIN) == 1
    assert "OGW_GATEWAY_KEY=b" in twice and "OGW_GATEWAY_KEY=a" not in twice


def test_should_not_override_password_when_user_set_it() -> None:
    assert app_env_defaults("OGW_ADMIN_PASSWORD=mine\n") == {"OGW_ADMIN_USER": "admin"}
