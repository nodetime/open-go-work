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


# ---- 前置环境:版本解析 + 与仓库根 README「环境要求」不漂移 ----
from stack_lib import MIN_PYTHON, REQUIREMENTS, format_version, parse_version  # noqa: E402

ROOT_README = Path(__file__).resolve().parents[4] / "README.md"


@pytest.mark.parametrize(("raw", "expected"), [
    ("uv 0.11.3 (x86_64-unknown-linux-gnu)", (0, 11, 3)),
    ("v22.23.2", (22, 23, 2)),
    ("2.1.322 (Claude Code)", (2, 1, 322)),
    ("git version 2.43.0", (2, 43, 0)),
    ("garbage", ()),
])
def test_should_parse_version_when_cli_prints_banner(raw: str, expected: tuple[int, ...]) -> None:
    assert parse_version(raw) == expected


def test_should_compare_versions_when_minimum_has_fewer_parts() -> None:
    assert parse_version("v22.12.0") >= (22, 12)
    assert not parse_version("v22.11.9") >= (22, 12)


def test_should_list_every_requirement_in_root_readme_when_constraints_change() -> None:
    """改了最低版本必须同步改根 README(反之亦然),否则这条红。"""
    readme = ROOT_README.read_text(encoding="utf-8")
    assert f"{format_version(MIN_PYTHON)}+" in readme
    for req in REQUIREMENTS:
        assert f"{format_version(req.minimum)}+" in readme, req.tool
        assert req.install in readme, req.tool


# ---- 托管策略(部署合并:./ogw 一套,systemd 可用即装成服务,否则后台进程) ----
from stack_lib import choose_supervisor, render_unit, unit_path_dirs  # noqa: E402

UNIT_TEMPLATE = Path(__file__).resolve().parents[2] / "systemd" / "open-go-work.service"


@pytest.mark.parametrize(("requested", "available", "expected"), [
    ("auto", True, "systemd"),
    ("auto", False, "process"),
    ("process", True, "process"),
    ("systemd", True, "systemd"),
])
def test_should_pick_supervisor_when_requested(requested: str, available: bool,
                                               expected: str) -> None:
    assert choose_supervisor(requested, systemd_available=available) == expected


def test_should_reject_systemd_when_user_manager_unavailable() -> None:
    with pytest.raises(ConfigError, match="systemd"):
        choose_supervisor("systemd", systemd_available=False)


def test_should_reject_unknown_supervisor_when_requested() -> None:
    with pytest.raises(ConfigError):
        choose_supervisor("docker", systemd_available=True)


def test_should_build_unit_path_from_tool_dirs_when_rendering() -> None:
    """claude 可能装在 pnpm/npm 全局目录而不在 nvm 下:PATH 按每个工具实际所在目录拼。"""
    dirs = unit_path_dirs(["/home/u/.local/bin/uv", "/opt/nvm/v22/bin/node",
                           "/opt/pnpm/bin/claude", None, "/usr/bin/docker"])
    assert dirs[:3] == ["/home/u/.local/bin", "/opt/nvm/v22/bin", "/opt/pnpm/bin"]
    assert dirs.count("/usr/bin") == 1 and "/bin" in dirs


def test_should_fill_every_placeholder_when_rendering_real_template() -> None:
    values = {"SERVER_DIR": "/srv/app", "UV_BIN": "/u/uv", "PATH": "/a:/b", "PORT": "8300",
              "HOST": "0.0.0.0", "HOME": "/home/u"}
    unit = render_unit(UNIT_TEMPLATE.read_text(encoding="utf-8"), values)
    assert "{{" not in unit and "ExecStart=/u/uv run uvicorn" in unit
    assert 'Environment="PATH=/a:/b"' in unit and "Restart=always" in unit


def test_should_reject_leftover_placeholder_when_rendering() -> None:
    with pytest.raises(ConfigError, match="MISSING"):
        render_unit("ExecStart={{MISSING}}", {})


# ---- 接管保护 + PATH 补全(部署技能 RED 基线暴露的两个隐患) ----
from stack_lib import foreign_config_keys, prepend_missing_dirs  # noqa: E402

PROD_LIKE_ENV = """OGW_ADMIN_USER=admin
OGW_ADMIN_KEY=abc123
OGW_GATEWAY_MODE=external
OGW_GATEWAY_URL=http://127.0.0.1:4000
OGW_GATEWAY_KEY=sk-prod
"""


def test_should_flag_guarded_keys_when_configured_outside_managed_block() -> None:
    """线上那种「由别的方式配好的 .env」:首次跑 ./ogw 会把这些键改写掉,必须先拦。"""
    assert foreign_config_keys(PROD_LIKE_ENV) == ["OGW_ADMIN_KEY", "OGW_GATEWAY_KEY", "OGW_GATEWAY_URL"]


def test_should_ignore_keys_when_inside_block_commented_or_empty() -> None:
    managed = merge_app_env("OGW_ADMIN_USER=admin\nOGW_ADMIN_KEY=\n", {"OGW_ADMIN_KEY": "x"})
    assert foreign_config_keys(managed) == []
    assert foreign_config_keys(f"{TAKEN_OVER_PREFIX}OGW_ADMIN_KEY=old\n# OGW_GATEWAY_KEY=y\n") == []


def test_should_prepend_only_missing_dirs_when_building_path() -> None:
    """新机刚装完 nvm,node 不在当前 PATH:npm/claude 的 shebang 是 env node,必须补进去。"""
    result = prepend_missing_dirs("/usr/bin:/bin", ["/home/u/.nvm/v22/bin", "/usr/bin", "/home/u/.local/bin"])
    assert result == "/home/u/.nvm/v22/bin:/home/u/.local/bin:/usr/bin:/bin"
