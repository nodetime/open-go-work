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
