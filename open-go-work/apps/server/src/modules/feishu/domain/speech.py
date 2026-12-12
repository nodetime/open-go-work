"""语音识别失败的归类与面向管理员的提示(纯函数)。

三类原因处置完全不同,所以必须分开说清楚:
- quota:飞书对租户给该接口的额度为 0(响应头 x-ogw-ratelimit-limit: 0,错误码 99991400;
  官方文档写明免费版不支持)。无解的是飞书这条路,出路是升级版本或改用第三方识别。
- permission:应用没开 speech_to_text:speech(99991672),错误里自带开通链接。
- other:网络、第三方 key 错误、音频问题等,不乱给建议。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from modules.feishu.domain.permission import extract_permission_url

QUOTA_CODE = "99991400"
PERMISSION_CODE = "99991672"
SPEECH_SCOPE = "speech_to_text:speech"

SttKind = Literal["quota", "permission", "other"]


@dataclass(frozen=True, slots=True)
class SttFailure:
    kind: SttKind
    permission_url: str = ""


def classify_stt_failure(message: str) -> SttFailure:
    url = extract_permission_url(message)
    if url or PERMISSION_CODE in message:
        return SttFailure("permission", url)
    if QUOTA_CODE in message:
        return SttFailure("quota")
    return SttFailure("other")


QUOTA_HINT = (
    "飞书语音识别在当前租户额度为 0(飞书官方文档写明免费版不支持)。可以:"
    "① 升级飞书版本后再试(具体版本与开通方式请咨询飞书客服或开放平台技术支持);"
    "② 由管理员配置第三方语音识别:在「设置 → 凭证配置中心」新建 OGW_STT_BASE_URL / "
    "OGW_STT_API_KEY / OGW_STT_MODEL 三条凭证(OpenAI 兼容接口,如 Groq、硅基流动、OpenAI),"
    "保存后立即生效,无需重启。"
)
PERMISSION_HINT_WITH_URL = (
    "机器人缺少飞书权限,请管理员点击链接开通(开通后需发布新版本才生效):\n{url}"
)
PERMISSION_HINT_BARE = (
    f"机器人缺少飞书权限 {SPEECH_SCOPE},请管理员在开发者后台「权限管理」开通并发布新版本。"
)


def user_hint(failure: SttFailure) -> str:
    if failure.kind == "permission":
        if failure.permission_url:
            return PERMISSION_HINT_WITH_URL.format(url=failure.permission_url)
        return PERMISSION_HINT_BARE
    if failure.kind == "quota":
        return QUOTA_HINT
    return ""
