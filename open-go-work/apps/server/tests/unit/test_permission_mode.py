"""会话三模式(auto/plan/bypass)领域单测:纯函数映射,零 IO。

语义:NULL/auto = 不传 --permission-mode(继承全局 defaultMode);
plan = 只读方案;bypass = 全放权。非法存储值一律兜底 auto(NULL)。
"""
from domain.permission_mode import MODES, cc_arg, label, normalize


def test_三模式常量与argv映射():
    """auto 与 bypass 同 argv 是无头 -p 的现实(009e5ac 热修):不传参/弱模式
    的确认提示无处弹,工具调用全拒——「能干活」的基线就是 bypassPermissions。"""
    assert {"auto", "plan", "bypass"} == MODES
    assert cc_arg(None) == "bypassPermissions"  # NULL = auto = 热修基线,零变化
    assert cc_arg("auto") == "bypassPermissions"
    assert cc_arg("plan") == "plan"  # 方案线保留只读(热修明确不动)
    assert cc_arg("bypass") == "bypassPermissions"


def test_normalize_非法值兜底auto():
    assert normalize(None) is None
    assert normalize("auto") == "auto"
    assert normalize("plan") == "plan"
    assert normalize("bypass") == "bypass"
    assert normalize("yolo") is None  # 非法 → None(=auto)
    assert normalize("") is None
    assert normalize(" PLAN ") == "plan"  # 宽容空白与大小写


def test_中文展示名():
    assert label(None) == "自动"
    assert label("auto") == "自动"
    assert label("plan") == "方案"
    assert label("bypass") == "全放权"
    assert label("yolo") == "自动"  # 非法值同兜底
