"""SPA fallback(R3):深链非磁盘路径回 index.html,API 与真静态资源不受影响。

用隔离 mini-app 挂 main._SpaStatic 同一个类——main 组装根的 lifespan
重(桥登录/迁移),单测不自启全服务。
"""
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from main import _SpaStatic, _web_dist


def _mini() -> TestClient:
    app = FastAPI()

    @app.get("/api/x")
    def api_x():
        raise HTTPException(401)

    app.mount("/", _SpaStatic(directory=str(_web_dist), html=True))
    return TestClient(app)


def test_深链回index_html():
    r = _mini().get("/chat/2/s/17")
    assert r.status_code == 200 and "text/html" in r.headers["content-type"]


def test_嵌套深链与根路径都通():
    c = _mini()
    for p in ("/", "/projects", "/messages"):
        assert c.get(p).status_code == 200


def test_api路由先注册不受fallback影响():
    assert _mini().get("/api/x").status_code == 401
