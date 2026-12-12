"""open-workd 协议契约:夹具 + 生成模型 + jsonschema 三方一致,常量与 TS 源对齐。"""
import json
import re
from pathlib import Path

import jsonschema
import pytest
from pydantic import BaseModel, TypeAdapter, ValidationError

from modules.open_workd.domain import protocol, protocol_gen

PACKAGE_DIR = Path(__file__).resolve().parents[2] / "../../packages/open-workd-protocol"
SCHEMA = json.loads((PACKAGE_DIR / "schema/open-workd-protocol.schema.json").read_text("utf-8"))
CONSTANTS_TS = (PACKAGE_DIR / "src/constants.ts").read_text("utf-8")


def _fixtures(kind: str) -> list[Path]:
    files = sorted((PACKAGE_DIR / "fixtures" / kind).glob("*.json"))
    assert files, f"未找到 {kind} 夹具"
    return files


def _schema_for(name: str) -> dict[str, object]:
    # 带上 $defs 以解析 #/$defs/<Name> 引用
    return {"$ref": f"#/$defs/{name}", "$defs": SCHEMA["$defs"]}


def _pydantic_accepts(path: Path) -> bool:
    model = getattr(protocol_gen, path.name.split(".")[0])
    try:
        TypeAdapter(model).validate_python(json.loads(path.read_text("utf-8")))
    except ValidationError:
        return False
    return True


def _jsonschema_accepts(path: Path) -> bool:
    schema = _schema_for(path.name.split(".")[0])
    validator = jsonschema.Draft202012Validator(schema, format_checker=jsonschema.FormatChecker())
    return validator.is_valid(json.loads(path.read_text("utf-8")))


@pytest.mark.parametrize("path", _fixtures("valid"), ids=lambda p: p.name)
def test_should_accept_valid_fixture_when_validated_by_generated_model(path: Path) -> None:
    assert _pydantic_accepts(path)


@pytest.mark.parametrize("path", _fixtures("invalid"), ids=lambda p: p.name)
def test_should_reject_invalid_fixture_when_validated_by_generated_model(path: Path) -> None:
    assert not _pydantic_accepts(path)


@pytest.mark.parametrize("path", _fixtures("valid") + _fixtures("invalid"), ids=lambda p: p.name)
def test_should_agree_with_jsonschema_when_validating_fixture(path: Path) -> None:
    assert _pydantic_accepts(path) == _jsonschema_accepts(path)


def test_should_have_generated_model_when_schema_defines_named_type() -> None:
    names = {
        name for name, obj in vars(protocol_gen).items()
        if isinstance(obj, type) and (issubclass(obj, BaseModel) or name == "NodeState")
    }
    missing = set(SCHEMA["$defs"]) - names
    assert not missing, f"schema 定义缺少生成模型: {missing}"


def _ts_block(export_name: str) -> dict[str, int | float | str]:
    match = re.search(rf"export const {export_name} = \{{(.*?)\}} as const;", CONSTANTS_TS, re.S)
    assert match, f"constants.ts 缺少 {export_name}"
    values: dict[str, int | float | str] = {}
    for key, expr in re.findall(r"^\s*(\w+):\s*([^,\n]+),", match.group(1), re.M):
        mib = re.fullmatch(r"(\d+) \* MIB", expr.strip())
        string = re.fullmatch(r'"([^"]*)"', expr.strip())
        if string:
            values[key] = string.group(1)
        elif mib:
            values[key] = int(mib.group(1)) * protocol.MIB
        else:
            values[key] = float(expr) if "." in expr else int(expr)
    return values


def _ts_scalar(export_name: str) -> str:
    match = re.search(rf"export const {export_name} = (.+?);", CONSTANTS_TS)
    assert match, f"constants.ts 缺少 {export_name}"
    return match.group(1).strip().strip('"')


def test_should_match_ts_when_comparing_protocol_version_and_ws_path() -> None:
    assert int(_ts_scalar("PROTOCOL_VERSION")) == protocol.PROTOCOL_VERSION
    assert _ts_scalar("WS_PATH") == protocol.WS_PATH


def test_should_match_ts_when_comparing_timing_constants() -> None:
    ts = _ts_block("TIMING")
    assert ts == {
        "handshakeTimeoutSeconds": protocol.HANDSHAKE_TIMEOUT_SECONDS,
        "signatureWindowSeconds": protocol.SIGNATURE_WINDOW_SECONDS,
        "heartbeatIntervalSeconds": protocol.HEARTBEAT_INTERVAL_SECONDS,
        "staleAfterSeconds": protocol.STALE_AFTER_SECONDS,
        "reconnectBackoffInitialSeconds": protocol.RECONNECT_BACKOFF_INITIAL_SECONDS,
        "reconnectBackoffMaxSeconds": protocol.RECONNECT_BACKOFF_MAX_SECONDS,
        "reconnectJitterRatio": protocol.RECONNECT_JITTER_RATIO,
        "enrollTokenTtlSeconds": protocol.ENROLL_TOKEN_TTL_SECONDS,
    }


def test_should_match_ts_when_comparing_stream_limits() -> None:
    assert _ts_block("STREAM_LIMITS") == {
        "segmentRollBytes": protocol.SEGMENT_ROLL_BYTES,
        "unackedBacklogMaxBytes": protocol.UNACKED_BACKLOG_MAX_BYTES,
        "retentionDaysAfterAcked": protocol.STREAM_RETENTION_DAYS_AFTER_ACKED,
    }


def test_should_match_ts_when_comparing_configure_limits_and_name_length() -> None:
    assert _ts_block("CONFIGURE_LIMITS") == {
        "maxConcurrencyMin": protocol.MAX_CONCURRENCY_MIN,
        "maxConcurrencyMax": protocol.MAX_CONCURRENCY_MAX,
    }
    assert int(_ts_scalar("ENROLL_NAME_MAX_LENGTH")) == protocol.ENROLL_NAME_MAX_LENGTH


def test_should_match_ts_when_comparing_error_codes() -> None:
    assert _ts_block("ERROR_CODES") == {
        "unauthenticated": protocol.ERROR_UNAUTHENTICATED,
        "pathOutOfBounds": protocol.ERROR_PATH_OUT_OF_BOUNDS,
        "concurrencyFull": protocol.ERROR_CONCURRENCY_FULL,
        "channelNotFound": protocol.ERROR_CHANNEL_NOT_FOUND,
        "versionIncompatible": protocol.ERROR_VERSION_INCOMPATIBLE,
        "harnessUnavailable": protocol.ERROR_HARNESS_UNAVAILABLE,
        "assessmentNotPassed": protocol.ERROR_ASSESSMENT_NOT_PASSED,
        "dockerUnavailable": protocol.ERROR_DOCKER_UNAVAILABLE,
        "deployFailed": protocol.ERROR_DEPLOY_FAILED,
        "transcriptChanged": protocol.ERROR_TRANSCRIPT_CHANGED,
    }


def test_should_match_ts_when_comparing_doctor_fake_markers() -> None:
    # 生产拒绝靠识别这两个标记;任一侧改名而另一侧未跟,默认配置会静默放行伪造评估
    assert _ts_block("DOCTOR_FAKE") == {
        "capability": protocol.DOCTOR_FAKE_CAPABILITY,
        "itemId": protocol.DOCTOR_FAKE_ITEM_ID,
    }


def _ts_list(export_name: str) -> tuple[str, ...]:
    match = re.search(rf"export const {export_name} = \[(.*?)\] as const;", CONSTANTS_TS, re.S)
    assert match, f"constants.ts 缺少 {export_name}"
    return tuple(re.findall(r'"([^"]*)"', match.group(1)))


def test_should_match_ts_when_comparing_v2_enum_lists() -> None:
    assert _ts_list("ENROLL_LABELS") == protocol.ENROLL_LABELS
    assert _ts_list("MODEL_SOURCES") == protocol.MODEL_SOURCES
    assert _ts_list("TUNNEL_TARGETS") == protocol.TUNNEL_TARGETS
    assert _ts_list("SESSION_SIGNALS") == protocol.SESSION_SIGNALS
    assert _ts_list("FS_WRITE_MODES") == protocol.FS_WRITE_MODES
    assert _ts_list("FS_ENTRY_KINDS") == protocol.FS_ENTRY_KINDS


def test_should_match_ts_when_comparing_git_allowed_subcommands() -> None:
    assert _ts_list("GIT_ALLOWED_SUBCOMMANDS") == protocol.GIT_ALLOWED_SUBCOMMANDS


def test_should_match_ts_when_comparing_v2_patterns_and_fs_limits() -> None:
    assert _ts_scalar("CHANNEL_PATTERN") == protocol.CHANNEL_PATTERN
    assert _ts_scalar("PTY_ID_PATTERN") == protocol.PTY_ID_PATTERN
    assert _ts_scalar("SHA256_PATTERN") == protocol.SHA256_PATTERN
    assert int(_ts_scalar("FS_LIST_DEPTH_MIN")) == protocol.FS_LIST_DEPTH_MIN
    assert int(_ts_scalar("FS_LIST_DEPTH_MAX")) == protocol.FS_LIST_DEPTH_MAX
    assert _ts_scalar("FS_READ_MAX_BYTES") == f"{protocol.FS_READ_MAX_BYTES // protocol.MIB} * MIB"
    assert _ts_scalar("PACK_MAX_BYTES") == f"{protocol.PACK_MAX_BYTES // protocol.MIB} * MIB"
