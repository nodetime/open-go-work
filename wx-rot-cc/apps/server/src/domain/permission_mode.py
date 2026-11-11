"""领域规则:会话三模式(auto / plan / bypass)纯函数映射,零 IO。

语义(docs/specs/2026-11-11-session-modes-design.md):
- auto(默认,存储 NULL):bypassPermissions——无头 -p 的「能干活」基线
  (009e5ac 热修:不传/弱模式的确认提示无处弹,工具调用全拒;权限收口
  靠项目工作区隔离,不靠 CLI 问答);
- plan:每轮只读调研出方案,平台接两段式审批(批准词劫持/审批卡);
- bypass(全放权):与 auto 同 argv——区别在显式确认的意图、切换警示与
  档案尾留痕(审计层区分),参数层无头现实下无更强放权位。

非法存储值一律兜底 auto:老库脏数据/手改库不炸运行链。
"""
from __future__ import annotations

MODES = {"auto", "plan", "bypass"}

# 平台值 → CC argv 值(009e5ac 语义固化:plan 只读,bypass 全放)
TO_CC_ARGV: dict[str, str] = {
    "auto": "bypassPermissions",
    "plan": "plan",
    "bypass": "bypassPermissions",
}

_LABELS = {"auto": "自动", "plan": "方案", "bypass": "全放权"}


def normalize(value: str | None) -> str | None:
    """校验+归一;None/空/非法 → None(=auto 兜底,永不抛)。"""
    if not value:
        return None
    v = value.strip().lower()
    return v if v in MODES else None


def cc_arg(value: str | None) -> str:
    """存储值 → runner 的 permission_mode 实参;None/非法 → auto 基线。"""
    normalized = normalize(value) or "auto"
    return TO_CC_ARGV[normalized]


def label(value: str | None) -> str:
    """中文展示名;非法值归 auto。"""
    normalized = normalize(value) or "auto"
    return _LABELS[normalized]
