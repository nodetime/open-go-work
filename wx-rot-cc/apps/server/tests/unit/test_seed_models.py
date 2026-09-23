"""种子脚本用例:build_seeds 纯函数(CC 网关配置 + 视觉模型 env → POST 体)+ 幂等过滤。

不碰网络:main() 的 HTTP 部分靠人工验收;此处只锁种子构造规则——
LM 码凭据来自 ~/.claude/settings.json 的 env 块,视觉模型来自 WXROT_VISION_MODEL。
"""
from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType


def _load() -> ModuleType:
    path = Path(__file__).resolve().parents[2] / "scripts" / "seed_models.py"
    spec = importlib.util.spec_from_file_location("seed_models", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


CC = {
    "model": "glm-5.3",
    "env": {
        "ANTHROPIC_BASE_URL": "https://open.bigmodel.cn/api/anthropic",
        "ANTHROPIC_API_KEY": "sk-test",
    },
}


def test_默认与视觉两条_带LM码凭据():
    seeds = _load().build_seeds(CC, "glm-5.3-flash")
    assert [s["alias"] for s in seeds] == ["glm-5.3", "glm-5.3-flash"]
    d, v = seeds
    assert d["litellm_model"] == "anthropic/glm-5.3"
    assert d["base_url"] == CC["env"]["ANTHROPIC_BASE_URL"]
    assert d["api_key"] == "sk-test"
    assert d["is_default"] is True and d["is_vision"] is False
    assert v["litellm_model"] == "anthropic/glm-5.3-flash"
    assert v["is_vision"] is True and v["is_default"] is False
    assert v["base_url"] == d["base_url"] and v["api_key"] == d["api_key"]


def test_视觉与默认同名_合并单条双标记():
    seeds = _load().build_seeds(CC, "glm-5.3")
    assert len(seeds) == 1
    assert seeds[0]["is_default"] is True and seeds[0]["is_vision"] is True


def test_缺凭据或缺模型_相应条目不产出():
    no_env = {"model": "glm-5.3"}  # 无 env 块 → 无凭据
    assert _load().build_seeds(no_env, "glm-5.3-flash") == []
    no_model = {"env": CC["env"]}  # 有凭据无默认模型 → 只出视觉
    seeds = _load().build_seeds(no_model, "glm-5.3-flash")
    assert [s["alias"] for s in seeds] == ["glm-5.3-flash"]
    assert [s["alias"] for s in _load().build_seeds(CC, "")] == ["glm-5.3"]  # 无视觉只出默认


def test_幂等过滤_已存在别名跳过():
    mod = _load()
    seeds = mod.build_seeds(CC, "glm-5.3-flash")
    pending = mod.pending({"glm-5.3"}, seeds)
    assert [s["alias"] for s in pending] == ["glm-5.3-flash"]
    assert mod.pending({"glm-5.3", "glm-5.3-flash"}, seeds) == []
