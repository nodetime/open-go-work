"""ADR-004 长驻池配置:默认开、30 分钟 TTL、池上限 6、env 一键回退。"""
from config import Settings


def test_长驻池默认值():
    s = Settings(_env_file=None)
    assert s.cc_persistent is True
    assert s.cc_idle_ttl_sec == 1800
    assert s.cc_pool_max == 6


def test_env一键回退_one_shot路径(monkeypatch):
    monkeypatch.setenv("WXROT_CC_PERSISTENT", "0")
    monkeypatch.setenv("WXROT_CC_IDLE_TTL_SEC", "60")
    monkeypatch.setenv("WXROT_CC_POOL_MAX", "2")
    s = Settings(_env_file=None)
    assert s.cc_persistent is False
    assert s.cc_idle_ttl_sec == 60
    assert s.cc_pool_max == 2
