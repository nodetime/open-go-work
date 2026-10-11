"""命脉状态(ADR-005):微信(通道)+ OSS(交付出)——OSS 探针带缓存防轮询打爆。"""
import time

from application.vitals import VitalsService


class FakeProbe:
    def __init__(self, result):
        self.result = result
        self.calls = 0

    async def __call__(self, name):
        self.calls += 1
        return self.result


def _svc(result, ttl=300):
    return VitalsService(oss_probe=FakeProbe(result), oss_ttl=ttl)


def test_微信在线直取不探测():
    v = _svc({"state": "ok", "detail": ""})
    st = v.snapshot(wechat="running")
    assert st["wechat"] == "ok"
    assert v._oss_probe.calls == 0  # 微信不触发 OSS 探测


def test_oss缓存窗口内不重复探测():
    v = _svc({"state": "ok", "detail": "bucket 可访问"})
    import asyncio
    for _ in range(3):
        st = asyncio.run(v.snapshot_async(wechat="running"))
    assert st["oss"]["state"] == "ok"
    assert v._oss_probe.calls == 1  # TTL 内只探一次


def test_oss缓存过期重探():
    v = _svc({"state": "ok", "detail": ""}, ttl=0)  # ttl=0 立即过期
    import asyncio
    asyncio.run(v.snapshot_async(wechat="running"))
    asyncio.run(v.snapshot_async(wechat="running"))
    assert v._oss_probe.calls == 2
