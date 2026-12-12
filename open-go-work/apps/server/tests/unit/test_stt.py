"""语音识别可插拔:OpenAI 兼容接口适配器 + 多后端依次尝试。"""

from __future__ import annotations

import httpx
import pytest

from application.speech import first_success
from infrastructure.stt_openai import OpenAICompatTranscriber


def _client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_should_post_multipart_to_audio_transcriptions_and_return_text() -> None:
    seen: dict = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["url"] = str(req.url)
        seen["auth"] = req.headers.get("authorization")
        seen["ctype"] = req.headers.get("content-type", "")
        seen["body"] = req.content
        return httpx.Response(200, json={"text": " 帮我看下日志 "})

    stt = OpenAICompatTranscriber(
        base_url="https://api.example.com/v1/",
        api_key="sk-secret",
        model="whisper-1",
        language="zh",
        client=_client(handler),
    )
    assert stt(b"OGGDATA") == "帮我看下日志"
    assert seen["url"] == "https://api.example.com/v1/audio/transcriptions"  # 末尾斜杠被规整
    assert seen["auth"] == "Bearer sk-secret"
    assert seen["ctype"].startswith("multipart/form-data")
    assert b"OGGDATA" in seen["body"] and b"whisper-1" in seen["body"] and b"zh" in seen["body"]


def test_should_raise_with_status_but_never_leak_the_api_key() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text='{"error":"bad key sk-secret"}')

    stt = OpenAICompatTranscriber(
        base_url="https://api.example.com/v1",
        api_key="sk-secret",
        model="m",
        client=_client(handler),
    )
    with pytest.raises(RuntimeError) as info:
        stt(b"x")
    assert "401" in str(info.value)
    assert "sk-secret" not in str(info.value)


def test_should_raise_on_network_error() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom")

    stt = OpenAICompatTranscriber(
        base_url="https://x/v1", api_key="k", model="m", client=_client(handler)
    )
    with pytest.raises(RuntimeError, match="语音识别服务"):
        stt(b"x")


def test_should_try_backends_in_order_and_stop_at_first_success() -> None:
    calls: list[str] = []

    def bad(audio: bytes) -> str:
        calls.append("bad")
        raise RuntimeError("down")

    def good(audio: bytes) -> str:
        calls.append("good")
        return "文字"

    def never(audio: bytes) -> str:
        calls.append("never")
        return "x"

    assert first_success([bad, good, never])(b"a") == "文字"
    assert calls == ["bad", "good"]


def test_should_report_every_backend_error_when_all_fail() -> None:
    def a(audio: bytes) -> str:
        raise RuntimeError("第三方 401")

    def b(audio: bytes) -> str:
        raise RuntimeError("飞书 99991400")

    with pytest.raises(RuntimeError) as info:
        first_success([a, b])(b"x")
    assert "第三方 401" in str(info.value) and "99991400" in str(info.value)


def test_should_fail_clearly_when_no_backend_is_configured() -> None:
    with pytest.raises(RuntimeError, match="没有可用"):
        first_success([])(b"x")


# ---------------------------------------------------------------- 配置现取:凭证中心改了立刻生效
def _chain(values: dict[str, str], calls: list):
    from application.speech import make_stt_chain

    def resolve(key: str) -> str:
        return values.get(key, "")

    def build(base_url: str, api_key: str, model: str, language: str):
        def transcribe(audio: bytes) -> str:
            calls.append(("third", base_url, api_key, model, language))
            return "第三方文字"

        return transcribe

    def native(audio: bytes) -> str:
        calls.append(("native",))
        return "飞书文字"

    return make_stt_chain(resolve, build, native)


def test_should_use_third_party_when_base_url_and_key_are_configured() -> None:
    calls: list = []
    chain = _chain({"OGW_STT_BASE_URL": "https://x/v1", "OGW_STT_API_KEY": "k"}, calls)
    assert chain(b"a") == "第三方文字"
    assert calls == [("third", "https://x/v1", "k", "whisper-1", "zh")]  # 模型/语言缺省值


def test_should_pass_configured_model_and_language() -> None:
    calls: list = []
    values = {
        "OGW_STT_BASE_URL": "https://x/v1",
        "OGW_STT_API_KEY": "k",
        "OGW_STT_MODEL": "whisper-large-v3",
        "OGW_STT_LANGUAGE": "en",
    }
    _chain(values, calls)(b"a")
    assert calls[0][3:] == ("whisper-large-v3", "en")


def test_should_fall_back_to_feishu_native_when_nothing_is_configured() -> None:
    calls: list = []
    assert _chain({}, calls)(b"a") == "飞书文字"
    assert calls == [("native",)]


def test_should_fall_back_when_only_half_of_the_config_is_present() -> None:
    calls: list = []
    # 缺地址:不能拿 key 去猜一个地址
    _chain({"OGW_STT_API_KEY": "k"}, calls)(b"a")
    assert calls == [("native",)]


def test_should_read_config_on_every_call_without_restart() -> None:
    calls: list = []
    values: dict[str, str] = {}
    chain = _chain(values, calls)
    chain(b"a")
    values.update(
        {"OGW_STT_BASE_URL": "https://x/v1", "OGW_STT_API_KEY": "k"}
    )  # 管理员刚在界面里新建
    chain(b"a")
    assert [c[0] for c in calls] == ["native", "third"]


def test_should_still_fall_back_to_native_when_the_third_party_fails() -> None:
    from application.speech import make_stt_chain

    def build(*a):
        def boom(audio: bytes) -> str:
            raise RuntimeError("401")

        return boom

    chain = make_stt_chain(
        lambda k: {"OGW_STT_BASE_URL": "https://x", "OGW_STT_API_KEY": "k"}.get(k, ""),
        build,
        lambda audio: "飞书兜底",
    )
    assert chain(b"a") == "飞书兜底"
