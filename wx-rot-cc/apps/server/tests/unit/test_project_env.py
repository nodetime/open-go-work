"""项目级 env 透传:项目 .claude/settings.json 的 env 段合并进 CC 子进程。

背景(2026-10-19 实案):CC 的 OTEL exporter 在启动早期读进程 env,项目级
settings.json 的 env 块注入时机太晚不生效——由 runner 读文件透传,
「项目开观测」仍是项目自描述(平台零配置)。
"""
import json

from infrastructure.claude_runner import _project_env


def test_读取项目env段_字符串值原样(tmp_path):
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "settings.json").write_text(json.dumps({
        "env": {"OTEL_EXPORTER_OTLP_ENDPOINT": "http://127.0.0.1:4318",
                "CLAUDE_CODE_ENABLE_TELEMETRY": "1"},
        "hooks": {"Stop": []},
    }), encoding="utf-8")
    env = _project_env(str(tmp_path))
    assert env["OTEL_EXPORTER_OTLP_ENDPOINT"] == "http://127.0.0.1:4318"
    assert env["CLAUDE_CODE_ENABLE_TELEMETRY"] == "1"


def test_无文件_无env段_坏JSON_都返回空(tmp_path):
    assert _project_env(str(tmp_path)) == {}  # 无 .claude 目录
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "settings.json").write_text(
        '{"env": null, "hooks": {}}', encoding="utf-8")
    assert _project_env(str(tmp_path)) == {}  # env 段缺失/null
    (tmp_path / ".claude" / "settings.json").write_text(
        "not-json", encoding="utf-8")
    assert _project_env(str(tmp_path)) == {}  # 坏 JSON 容错


def test_非字符串值转字符串_嵌套结构剔除(tmp_path):
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "settings.json").write_text(json.dumps({
        "env": {"PORT": 4318, "FLAG": True, "BAD": {"x": 1}},
    }), encoding="utf-8")
    env = _project_env(str(tmp_path))
    assert env == {"PORT": "4318", "FLAG": "True"}  # 标量转 str,dict 剔除


def test_观测env段_写入与撤除_保留无关内容(tmp_path):
    """写入只动观测八键;撤除清八键;其他 env 键与 hooks 原样保留。"""
    from infrastructure.claude_runner import write_observability_env
    import time
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "settings.json").write_text(json.dumps({
        "env": {"KEEP_ME": "1", "TRACE_TO_LANGFUSE": "stale"},
        "hooks": {"Stop": [{"hooks": []}]},
    }), encoding="utf-8")

    write_observability_env(str(tmp_path), {
        "CLAUDE_CODE_ENABLE_TELEMETRY": "1",
        "OTEL_TRACES_EXPORTER": "otlp",
        "OTEL_EXPORTER_OTLP_PROTOCOL": "http/json",
        "OTEL_EXPORTER_OTLP_ENDPOINT": "http://127.0.0.1:3000/api/public/otel",
        "OTEL_EXPORTER_OTLP_HEADERS": "authorization=Basic eA==",
    })
    d = json.loads((tmp_path / ".claude" / "settings.json").read_text("utf-8"))
    assert d["env"]["CLAUDE_CODE_ENABLE_TELEMETRY"] == "1"
    assert d["env"]["OTEL_EXPORTER_OTLP_PROTOCOL"] == "http/json"
    assert "TRACE_TO_LANGFUSE" not in d["env"]   # 旧 hook 键顺带被清
    assert d["env"]["KEEP_ME"] == "1"          # 无关键保留
    assert d["hooks"]["Stop"] == [{"hooks": []}]  # hooks 保留

    write_observability_env(str(tmp_path), None)  # 撤除
    d = json.loads((tmp_path / ".claude" / "settings.json").read_text("utf-8"))
    assert "CLAUDE_CODE_ENABLE_TELEMETRY" not in d["env"]
    assert "OTEL_EXPORTER_OTLP_PROTOCOL" not in d["env"]
    assert d["env"] == {"KEEP_ME": "1"}
    assert "hooks" in d
