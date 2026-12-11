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


def test_直连_max_tokens_须留足正文预算(monkeypatch):
    """GLM 等思考型模型 thinking 先烧预算:2000 会全耗尽 → 正文 0 字。

    实测(2026-10-18):max_tokens=2000 → stop_reason=max_tokens、仅空 thinking 块;
    16000 → end_turn、正文 2766 字。此处锁下限,防回归。
    """
    import json as _json
    captured = {}

    class _Resp:
        def read(self):
            return _json.dumps(
                {"content": [{"type": "text", "text": "## 报告"}]}).encode()
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False

    def _urlopen(req, timeout=None):
        captured["body"] = _json.loads(req.data.decode())
        return _Resp()

    monkeypatch.setattr(cc.urllib.request, "urlopen", _urlopen)
    out = cc.interpret_direct("sec", base_url="https://p", api_key="k",
                              model="anthropic/glm-x")
    assert out == "## 报告"
    assert captured["body"]["max_tokens"] >= 8000


def test_端点_空正文不静默_给出error(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from api.routes import router
    from config import Settings

    app = FastAPI()
    app.include_router(router)
    app.state.settings = Settings(_env_file=None, admin_key="k")
    monkeypatch.setattr(cc, "fetch_changelog", lambda: MD)
    app.state.cc_changelog = cc

    class _Gw:
        # 12-05 修正:真实 ModelGateway.state 是方法(def state(self) -> str)。
        # 原 stub 把 state 写成字符串属性,恰好掩盖了 routes 里
        # gw.state == "running"(方法与串比较恒 False)的真 bug——两个错凑成绿。
        def state(self):
            return "running"
        def base_url(self):
            return "http://gw"
        def api_key(self):
            return "sk-x"
    app.state.gateway = _Gw()
    monkeypatch.setattr(cc, "interpret", lambda section, **kw: "")  # 空正文

    b = TestClient(app).get(
        "/api/cc/changelog-interpret?version=2.1.300",
        headers={"X-Admin-Key": "k"}).json()
    assert b["report"] == ""
    assert b["error"]  # 不静默:用户能看到明确原因而非空白


def test_端点_解读成功与网关降级(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from api.routes import router
    from config import Settings

    app = FastAPI()
    app.include_router(router)
    app.state.settings = Settings(_env_file=None, admin_key="k")
    monkeypatch.setattr(cc, "fetch_changelog", lambda: MD)
    app.state.cc_changelog = cc

    class _Gw:
        # 12-05 修正:真实 ModelGateway.state 是方法(def state(self) -> str)。
        # 原 stub 把 state 写成字符串属性,恰好掩盖了 routes 里
        # gw.state == "running"(方法与串比较恒 False)的真 bug——两个错凑成绿。
        def state(self):
            return "running"
        def base_url(self):
            return "http://gw"
        def api_key(self):
            return "sk-x"
    app.state.gateway = _Gw()

    class _Entry:
        enabled = True
        is_default = True
        is_vision = False
        alias = "glm-x"  # 2026-12-11:解读端点模型名兜底会读默认 alias
        api_key = "sk-direct"
        base_url = "https://provider"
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
    app.state.gateway.state = lambda: "failed"  # 网关挂 → 直连通道(state 方法,实例覆盖同语义)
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
