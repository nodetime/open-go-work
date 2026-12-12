"""语音识别适配器:OpenAI 兼容的 /audio/transcriptions(OpenAI、Groq、硅基流动等均兼容)。

同步调用(放线程里跑)。错误信息只带状态码与截断的响应体,绝不带 API key。
"""

from __future__ import annotations

import httpx

DEFAULT_TIMEOUT_SEC = 60.0
ERROR_BODY_CHARS = 160
# 飞书语音是 ogg 封装的 opus;主流 Whisper 兼容服务都认 ogg
AUDIO_FILENAME = "voice.ogg"
AUDIO_CONTENT_TYPE = "audio/ogg"


class OpenAICompatTranscriber:
    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        language: str = "",
        client: httpx.Client | None = None,
    ) -> None:
        self._url = base_url.rstrip("/") + "/audio/transcriptions"
        self._key = api_key
        self._model = model
        self._language = language
        self._client = client or httpx.Client(timeout=DEFAULT_TIMEOUT_SEC)

    def __call__(self, audio: bytes) -> str:
        data = {"model": self._model, "response_format": "json"}
        if self._language:
            data["language"] = self._language
        try:
            resp = self._client.post(
                self._url,
                headers={"Authorization": f"Bearer {self._key}"},
                data=data,
                files={"file": (AUDIO_FILENAME, audio, AUDIO_CONTENT_TYPE)},
            )
        except httpx.HTTPError as exc:
            raise RuntimeError(f"语音识别服务连接失败:{type(exc).__name__}") from exc
        if resp.status_code >= 400:
            body = resp.text.replace(self._key, "***")[:ERROR_BODY_CHARS]
            raise RuntimeError(f"语音识别服务返回 {resp.status_code}:{body}")
        try:
            return str(resp.json().get("text", "")).strip()
        except ValueError as exc:
            raise RuntimeError("语音识别服务返回了非 JSON 内容") from exc
