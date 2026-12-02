"""时间线条目类型词汇表 v1(P0 地基 S3,纯函数无 IO)。

工具名 → 六类条目类型:后续阶段前端按此分级渲染(命令卡/文件改动卡/
子代理卡/审批卡/检索卡/其余);派生不落库——/turns 组装时现算,
词汇表升级即全量生效,不吃存量行。uuid 对账见 turn_event 的新列,
与此处正交。
"""
from __future__ import annotations

# 条目类型值域(封闭集):前端 P3 按此渲染,新增类目须走词汇表版本升级
ITEM_CLASSES: dict[str, str] = {
    # 文件改动:核心四件套(代码/笔记的写路径)
    "edit": "file_change",
    "write": "file_change",
    "multiedit": "file_change",
    "notebookedit": "file_change",
    # 子代理:编排三别名(CC 原生 Agent / 旧名 Task / 自研 Dispatch)
    "agent": "subagent",
    "task": "subagent",
    "dispatch": "subagent",
    # 审批:提问 / 审批请求 / 计划模式退出(都要用户点头的动作)
    "askuserquestion": "approval",
    "requestapproval": "approval",
    "exitplanmode": "approval",
    # 检索:网页与本地文件查找五件套
    "websearch": "search",
    "webfetch": "search",
    "grep": "search",
    "glob": "search",
    "search": "search",
    # command_execution 不走本表:Bash 家族按前缀匹配(见 item_class),
    # BashOutput / BashExec 等衍生工具名无需逐个登记
}

# Bash 前缀族:命中即 command_execution(大小写不敏感在 item_class 内统一处理)
_COMMAND_PREFIX = "bash"


def item_class(tool: str) -> str:
    """工具名 → 时间线条目类型(词汇表 v1,六类)。

    未知工具归 other(含空 tool:thinking/tool_result 步骤天然无工具名);
    大小写不敏感——插件自定义工具的大小写偶有漂移,比对统一先 lower。
    """
    name = (tool or "").strip().lower()
    if not name:
        return "other"
    if name.startswith(_COMMAND_PREFIX):
        return "command_execution"
    return ITEM_CLASSES.get(name, "other")
