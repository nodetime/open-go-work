"""语音识别失败的归类与提示(纯函数)。"""

from modules.feishu.domain.speech import classify_stt_failure, user_hint

URL = "https://open.feishu.cn/app/cli_a1b2c3d4e5f6g7h8/auth?q=speech_to_text:speech&op_from=openapi"


def test_should_classify_zero_quota_by_feishu_frequency_limit_code() -> None:
    f = classify_stt_failure("飞书语音识别失败:code=99991400 msg=request trigger frequency limit")
    assert f.kind == "quota"


def test_should_classify_missing_scope_and_keep_the_grant_url() -> None:
    f = classify_stt_failure(f"code=99991672 Access denied. {URL}。")
    assert (f.kind, f.permission_url.startswith("https://open.feishu.cn/app/cli_")) == (
        "permission",
        True,
    )


def test_should_classify_scope_error_without_url_as_permission() -> None:
    assert classify_stt_failure("code=99991672 Access denied").kind == "permission"


def test_should_classify_everything_else_as_other() -> None:
    assert classify_stt_failure("语音识别服务返回 401:bad key").kind == "other"
    assert classify_stt_failure("").kind == "other"


def test_should_give_quota_hint_with_both_ways_out() -> None:
    hint = user_hint(classify_stt_failure("code=99991400"))
    assert "额度" in hint and "免费版" in hint
    assert "OGW_STT" in hint  # 第三方识别的配置入口
    assert "升级" in hint  # 官方路径:升级飞书版本


def test_should_give_permission_hint_with_url_or_scope_name() -> None:
    with_url = user_hint(classify_stt_failure(f"code=99991672 {URL}"))
    assert "https://open.feishu.cn/app/cli_" in with_url
    bare = user_hint(classify_stt_failure("code=99991672 denied"))
    assert "speech_to_text:speech" in bare and "https://" not in bare


def test_should_give_no_hint_for_other_failures() -> None:
    assert user_hint(classify_stt_failure("连接超时")) == ""
