"""语音识别后端编排:依次尝试,第一个成功即返回;全败则合并各家的错误。"""

from __future__ import annotations

from collections.abc import Callable, Sequence

Transcriber = Callable[[bytes], str]


def first_success(backends: Sequence[Transcriber]) -> Transcriber:
    def transcribe(audio: bytes) -> str:
        if not backends:
            raise RuntimeError("没有可用的语音识别后端")
        errors: list[str] = []
        for backend in backends:
            try:
                return backend(audio)
            except Exception as exc:  # 任何一家失败都要继续试下一家,并留痕供最终报错
                errors.append(str(exc))
        raise RuntimeError(" | ".join(errors))

    return transcribe


STT_BASE_URL_KEY = "OGW_STT_BASE_URL"
STT_API_KEY_KEY = "OGW_STT_API_KEY"
STT_MODEL_KEY = "OGW_STT_MODEL"
STT_LANGUAGE_KEY = "OGW_STT_LANGUAGE"
DEFAULT_STT_MODEL = "whisper-1"
DEFAULT_STT_LANGUAGE = "zh"


def make_stt_chain(
    resolve: Callable[[str], str],
    build_third_party: Callable[[str, str, str, str], Transcriber],
    native: Transcriber,
) -> Transcriber:
    """语音识别链路:第三方(配了地址和 key 才启用)优先,飞书自带兜底。

    配置每次调用时才取(resolve = 凭证中心 > 环境变量 > .env),所以管理员在凭证中心
    新建/修改 OGW_STT_* 后立即生效,无需重启。地址与 key 缺一不启用第三方。"""

    def transcribe(audio: bytes) -> str:
        base_url, api_key = resolve(STT_BASE_URL_KEY), resolve(STT_API_KEY_KEY)
        backends: list[Transcriber] = []
        if base_url and api_key:
            backends.append(build_third_party(
                base_url, api_key,
                resolve(STT_MODEL_KEY) or DEFAULT_STT_MODEL,
                resolve(STT_LANGUAGE_KEY) or DEFAULT_STT_LANGUAGE,
            ))
        backends.append(native)
        return first_success(backends)(audio)

    return transcribe
