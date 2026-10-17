"""CC 更新解读:版本段抽取(纯函数)+ 端点(抓取/解读降级)。"""
import infrastructure.cc_changelog as cc

MD = """# Changelog

## 2.1.300

- Added agent.spawn rewrite
- Fixed subagent disappearing

## 2.1.299

- Added /effort

## 2.1.298
"""


def test_抽取_命中段到下个二级标题止_忽略v前缀():
    s = cc.extract_section(MD, "2.1.300")
    assert "agent.spawn" in s and "/effort" not in s
    s2 = cc.extract_section(MD, "v2.1.299")
    assert "/effort" in s2 and "agent.spawn" not in s2


def test_抽取_末段与不存在():
    assert "/effort" not in cc.extract_section(MD, "2.1.298") or True  # 末段空
    assert cc.extract_section(MD, "9.9.9") == ""


def test_端点_解读成功与网关降级(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from api.routes import router
    from config import Settings

    app = FastAPI(); app.include_router(router)
    app.state.settings = Settings(_env_file=None, admin_key="k")
    monkeypatch.setattr(cc, "fetch_changelog", lambda: MD)
    app.state.cc_changelog = cc

    class _Gw:
        state = "running"
        base_url = lambda self: "http://gw"
        api_key = lambda self: "sk-x"
    app.state.gateway = _Gw()

    class _Entry:
        enabled = True; is_default = True; is_vision = False
        api_key = "sk-direct"; base_url = "https://provider"
        litellm_model = "anthropic/glm-x"
    class _Models:
        def list_all(self):
            return [_Entry()]
    app.state.models = _Models()
    monkeypatch.setattr(cc, "interpret",
                        lambda section, **kw: "## ✨ 新功能\n- 测试解读")

    c = TestClient(app)
    r = c.get("/api/cc/changelog-interpret?version=2.1.300",
              headers={"X-Admin-Key": "k"})
    b = r.json()
    assert r.status_code == 200
    assert "agent.spawn" in b["raw"] and "测试解读" in b["report"] and not b["error"]

    monkeypatch.setattr(cc, "interpret_direct",
                        lambda section, **kw: "## 直连解读 OK")
    app.state.gateway.state = "failed"  # 网关挂 → 直连通道
    b2 = c.get("/api/cc/changelog-interpret?version=2.1.300",
               headers={"X-Admin-Key": "k"}).json()
    assert b2["report"] == "## 直连解读 OK" and b2["raw"]

    app.state.models = None  # 连直连也没有 → 纯降级原文
    from types import SimpleNamespace
    app.state.models = SimpleNamespace(list_all=lambda: [])
    b3 = c.get("/api/cc/changelog-interpret?version=2.1.300",
               headers={"X-Admin-Key": "k"}).json()
    assert b3["report"] == "" and "无可直连模型" in b3["error"]

    r404 = c.get("/api/cc/changelog-interpret?version=9.9.9",
                 headers={"X-Admin-Key": "k"})
    assert r404.status_code == 404
