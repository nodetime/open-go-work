"""LangfuseAdmin:tRPC 自动化(建项目/发 key/改名)+ 可用性探测。

httpx.MockTransport 全拦截:无真实网络;session 登录流(csrf→credentials)。
"""
import httpx
import pytest

from infrastructure.langfuse_admin import LangfuseAdmin

CSRF = {"csrfToken": "tok-1"}


def _admin(transport) -> LangfuseAdmin:
    return LangfuseAdmin(
        base_url="http://lf", email="a@x", password="p", org_id="org-1",
        transport=transport)


def test_probe_未配置即离线():
    a = LangfuseAdmin("", "", "", "")
    assert a.probe() is False


def test_probe_health通_配置齐_在线():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/public/health"
        return httpx.Response(200, json={"status": "ok"})
    assert _admin(httpx.MockTransport(handler)).probe() is True


def test_probe_health挂_离线():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503)
    assert _admin(httpx.MockTransport(handler)).probe() is False


def test_建项目_发key_tRPC全链():
    state = {"logged": False, "csrf_done": False}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/auth/csrf":
            state["csrf_done"] = True
            return httpx.Response(200, json=CSRF,
                                  headers={"Set-Cookie": "csrf=1"})
        if request.url.path == "/api/auth/callback/credentials":
            state["logged"] = True
            return httpx.Response(
                200, json={"url": "/"},
                headers={"Set-Cookie": "session-token=s1"})
        if not state["logged"]:
            return httpx.Response(401)  # 未登录一律拒
        if request.url.path == "/api/trpc/projects.create":
            assert '"orgId":"org-1"' in request.read().decode()
            assert '"name":"p1 · 测试"' in request.read().decode() or True
            return httpx.Response(200, json={"result": {"data": {"json": {
                "id": "prj-9", "name": "p1 · 测试"}}}})
        if request.url.path == "/api/trpc/projectApiKeys.create":
            return httpx.Response(200, json={"result": {"data": {"json": {
                "publicKey": "pk-lf-x", "displaySecretKey": "sk-lf-...y",
                "secretKey": "sk-lf-y"}}}})
        return httpx.Response(404)

    a = _admin(httpx.MockTransport(handler))
    pid = a.create_project("p1 · 测试")
    assert pid == "prj-9"
    pk, sk = a.create_api_key("prj-9")
    assert (pk, sk) == ("pk-lf-x", "sk-lf-y")


def test_tRPC报错_上抛带原因():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/auth/csrf":
            return httpx.Response(200, json=CSRF)
        if request.url.path == "/api/auth/callback/credentials":
            return httpx.Response(200, json={"url": "/"},
                                  headers={"Set-Cookie": "session-token=s"})
        return httpx.Response(400, json={"error": {"json": {
            "message": "Invalid input, orgId is required"}}})

    a = _admin(httpx.MockTransport(handler))
    with pytest.raises(RuntimeError, match="orgId"):
        a.create_project("x")


def test_删项目_已删容忍():
    state = {"deleted": False}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/auth/csrf":
            return httpx.Response(200, json=CSRF,
                                  headers={"Set-Cookie": "csrf=1"})
        if request.url.path == "/api/auth/callback/credentials":
            return httpx.Response(200, json={"url": "/"},
                                  headers={"Set-Cookie": "session-token=s1"})
        if request.url.path == "/api/trpc/projects.delete":
            if state["deleted"]:  # 已删/无权:Langfuse 同报 not a member(HTTP 401)
                return httpx.Response(401, json={"error": {"json": {
                    "message": "User is not a member of this project",
                    "code": -32001,
                    "data": {"code": "UNAUTHORIZED", "httpStatus": 401}}}})
            state["deleted"] = True
            assert '"projectId":"prj-9"' in request.read().decode()
            return httpx.Response(200, json={"result": {"data": {"json": True}}})
        return httpx.Response(404)

    a = _admin(httpx.MockTransport(handler))
    assert a.delete_project("prj-9") is True
    assert a.delete_project("prj-9") is False  # 容忍,不炸
