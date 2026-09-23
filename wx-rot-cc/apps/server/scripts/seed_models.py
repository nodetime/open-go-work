#!/usr/bin/env python3
"""模型目录种子:把 LM 码(GLM 编码套餐)网关与视觉模型种进 model_config。

免手动在管理台逐条配置:凭据全部就地取材,不落新文件——
  ~/.claude/settings.json  env 块的 ANTHROPIC_BASE_URL / ANTHROPIC_API_KEY
                           + 顶层 model(默认模型,即 CC 自己在用的)
  ../.env                  WXROT_VISION_MODEL(视觉模型)
通道:GET /api/models 查存量,POST /api/models 补缺(同 alias 跳过,幂等);
写操作自带网关热重启,无需手动 systemctl。用法:python3 scripts/seed_models.py
"""
from __future__ import annotations

import json
import urllib.request
from pathlib import Path

BASE = "http://127.0.0.1:8300"
CC_SETTINGS = Path.home() / ".claude" / "settings.json"


def _env(key: str) -> str:
    for line in (Path(__file__).resolve().parent.parent / ".env").read_text().splitlines():
        if line.startswith(f"{key}="):
            return line.split("=", 1)[1].strip()
    return ""


def build_seeds(cc_settings: dict, vision_model: str) -> list[dict]:
    """CC 网关配置 + 视觉模型 env → 种子条目(POST 体形状)。

    凭据齐但缺 model / 缺 vision 时只产出可得条目;两者同名合并单条双标记
    (router 的 default/vision 各取首个启用位,单条双标记语义等价)。
    """
    env = cc_settings.get("env", {})
    base_url = env.get("ANTHROPIC_BASE_URL", "").strip()
    api_key = env.get("ANTHROPIC_API_KEY", "").strip()
    model = str(cc_settings.get("model", "")).strip()
    vision = vision_model.strip()
    if not (base_url and api_key):
        return []
    seeds: list[dict] = []

    def entry(alias: str, is_default: bool = False, is_vision: bool = False) -> dict:
        return {
            "alias": alias,
            "litellm_model": f"anthropic/{alias}",
            "base_url": base_url,
            "api_key": api_key,
            "is_default": is_default,
            "is_vision": is_vision,
            "remark": "LM码·GLM编码套餐" if is_default else "视觉模型",
        }

    if model and vision == model:
        seeds.append(entry(model, is_default=True, is_vision=True))
        return seeds
    if model:
        seeds.append(entry(model, is_default=True))
    if vision:
        seeds.append(entry(vision, is_vision=True))
    return seeds


def pending(existing: set[str], seeds: list[dict]) -> list[dict]:
    """幂等过滤:已存在的 alias 跳过(重复跑无副作用)。"""
    return [s for s in seeds if s["alias"] not in existing]


def main() -> int:
    cc = json.loads(CC_SETTINGS.read_text())
    seeds = build_seeds(cc, _env("WXROT_VISION_MODEL"))
    if not seeds:
        print("未取到可种条目:检查 ~/.claude/settings.json 的 env 块与 .env 的 WXROT_VISION_MODEL")
        return 1
    key = _env("WXROT_ADMIN_KEY")
    auth = {"X-Admin-Key": key}

    def call(method: str, path: str, body: dict | None = None) -> dict:
        req = urllib.request.Request(
            BASE + path, method=method,
            headers=auth | ({"Content-Type": "application/json"} if body else {}),
            data=json.dumps(body).encode() if body else None)
        with urllib.request.urlopen(req, timeout=60) as r:  # 写操作 await 网关重启
            return json.loads(r.read())

    models = call("GET", "/api/models")
    todo = pending({m["alias"] for m in models["models"]}, seeds)
    for s in todo:
        item = call("POST", "/api/models", s)
        print(f"✓ 已种 {item['alias']} → {item['litellm_model']}"
              f"{'(默认)' if item['is_default'] else ''}{'(视觉)' if item['is_vision'] else ''}")
    if not todo:
        print("模型目录已齐,无需补种")
    state = call("GET", "/api/models")["gateway"]
    print(f"网关:{state['state']} @127.0.0.1:{state['port']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
