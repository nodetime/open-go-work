"""CC 更新解读:GitHub CHANGELOG 抓取 + 版本段抽取 + 网关 LLM 中文解读。

抓取/解读全是同步网络 IO——调用方(routes)一律 asyncio.to_thread。
"""
from __future__ import annotations

import json
import time
import urllib.request

_URL = "https://raw.githubusercontent.com/anthropics/claude-code/main/CHANGELOG.md"
_cache: dict[str, tuple[float, str]] = {}
_TTL = 3600.0  # changelog 一小时一版足够(发版没那么勤)


def fetch_changelog() -> str:
    """拉官方 CHANGELOG.md(带 TTL 缓存);网络失败上抛由端点转 502。"""
    hit = _cache.get("md")
    if hit and time.monotonic() - hit[0] < _TTL:
        return hit[1]
    with urllib.request.urlopen(_URL, timeout=20) as r:
        md = r.read().decode("utf-8")
    _cache["md"] = (time.monotonic(), md)
    return md


def extract_section(md: str, version: str) -> str:
    """## x.y.z 段到下一个 ## 止;version 带/不带 v 前缀均可。"""
    v = version.strip().lstrip("vV")
    out: list[str] = []
    capture = False
    for ln in md.splitlines():
        if ln.startswith("## "):
            if capture:
                break
            capture = ln[3:].strip().lstrip("vV") == v
            if capture:
                out.append(f"## {v}")
        elif capture:
            out.append(ln)
    return "\n".join(out).strip()


_PROMPT = """你是资深工程顾问。下面是 Claude Code CLI 某版本的官方更新日志(英文)。
请输出中文解读报告,严格三段(markdown 二级标题,顺序固定):
## ✨ 新功能
## 🔧 修复
## 🎯 对我们的影响

背景:我们在 FastAPI 服务里以长驻子进程池运行 claude CLI(stream-json 双通道),
经微信通道服务终端用户。第三段重点关注:影响稳定性/长驻池/编排(Agent、
workflow)/API 语义的条目;无关痛痒的条目合并一句话即可,别凑字数。

更新日志:
{section}"""


def interpret(section: str, *, base_url: str, api_key: str, model: str) -> str:
    """走本机 litellm 网关(OpenAI 兼容)出中文解读;失败上抛由端点降级。"""
    body = json.dumps({
        "model": model, "temperature": 0.2,
        "messages": [
            {"role": "system",
             "content": "你是精炼的技术译解员,输出中文 markdown,不写前言后语。"},
            {"role": "user", "content": _PROMPT.format(section=section)},
        ],
    }).encode()
    req = urllib.request.Request(
        f"{base_url}/v1/chat/completions", data=body, method="POST",
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {api_key}"})
    with urllib.request.urlopen(req, timeout=120) as r:
        data = json.loads(r.read())
    return data["choices"][0]["message"]["content"]


def interpret_direct(section: str, *, base_url: str, api_key: str,
                     model: str) -> str:
    """Anthropic Messages 兼容直连(网关未启时的通道,与 CC 直连同款)。

    model 传 litellm_model(如 anthropic/glm-5.3),此处剥 provider 前缀。
    """
    m = model.split("/", 1)[-1]
    # 思考型模型 thinking 先烧预算:2000 会截断到正文 0 字(实测),16000 稳出全文
    body = json.dumps({
        "model": m, "max_tokens": 16000, "temperature": 0.2,
        "system": "你是精炼的技术译解员,输出中文 markdown,不写前言后语。",
        "messages": [{"role": "user", "content": _PROMPT.format(section=section)}],
    }).encode()
    req = urllib.request.Request(
        f"{base_url.rstrip('/')}/v1/messages", data=body, method="POST",
        headers={"Content-Type": "application/json",
                 "x-api-key": api_key, "anthropic-version": "2023-06-01"})
    with urllib.request.urlopen(req, timeout=120) as r:
        data = json.loads(r.read())
    return "".join(b.get("text", "") for b in data.get("content", []))
