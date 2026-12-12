"""飞书「缺权限」错误里自带开通链接:提取出来发给用户,管理员点开即可授权。
提取规则参照官方 openclaw-lark 的 permission-url.ts。"""

from modules.feishu.domain.permission import extract_permission_url

REAL = (
    "Access denied. One of the following scopes is required: [speech_to_text:speech]. "
    "应用尚未开通所需的应用身份权限:[speech_to_text:speech],点击链接申请并开通任一权限即可:"
    "https://open.feishu.cn/app/cli_a1b2c3d4e5f6g7h8/auth?q=speech_to_text:speech&op_from=openapi&token_type=tenant"
)


def test_should_extract_grant_url_from_feishu_error_message() -> None:
    url = extract_permission_url(REAL)
    assert url.startswith("https://open.feishu.cn/app/cli_a1b2c3d4e5f6g7h8/auth")
    assert "q=speech_to_text" in url


def test_should_keep_only_the_highest_priority_scope_read_over_write() -> None:
    msg = (
        "缺权限 https://open.feishu.cn/app/cli_x/auth"
        "?q=im:message:write,im:message:readonly,im:chat&op_from=openapi 请开通"
    )
    url = extract_permission_url(msg)
    assert "q=im%3Amessage%3Areadonly" in url or "q=im:message:readonly" in url
    assert "write" not in url


def test_should_strip_trailing_punctuation_glued_to_the_url() -> None:
    msg = "请开通:https://open.feishu.cn/app/cli_x/auth?q=im:resource&token_type=tenant。然后重试"
    assert extract_permission_url(msg).endswith("token_type=tenant")


def test_should_return_empty_string_when_there_is_no_url() -> None:
    assert extract_permission_url("code=500 msg=internal error") == ""
    assert extract_permission_url("") == ""


def test_should_ignore_non_feishu_app_links() -> None:
    assert extract_permission_url("see https://example.com/app/x?q=a") == ""
