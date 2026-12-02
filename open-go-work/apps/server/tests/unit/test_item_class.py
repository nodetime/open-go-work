"""item_class 词汇表(P0 地基 S3):工具名 → 时间线条目类型,纯函数无 IO。

六类起步(轻量拍板):file_change / command_execution / subagent /
approval / search / other。大小写不敏感;未知与空 tool 一律 other。
"""
import pytest

from domain.item_class import ITEM_CLASSES, item_class


@pytest.mark.parametrize(
    ("tool", "expected"),
    [
        # file_change:文件改动四件套
        ("Edit", "file_change"),
        ("Write", "file_change"),
        ("MultiEdit", "file_change"),
        ("NotebookEdit", "file_change"),
        # command_execution:Bash 及任何带 Bash 前缀的(BashOutput 等)
        ("Bash", "command_execution"),
        ("BashOutput", "command_execution"),
        ("bash", "command_execution"),
        # subagent:编排三别名
        ("Agent", "subagent"),
        ("Task", "subagent"),
        ("Dispatch", "subagent"),
        # approval:审批/提问/计划退出
        ("AskUserQuestion", "approval"),
        ("RequestApproval", "approval"),
        ("ExitPlanMode", "approval"),
        # search:检索五件套
        ("WebSearch", "search"),
        ("WebFetch", "search"),
        ("Grep", "search"),
        ("Glob", "search"),
        ("Search", "search"),
    ],
)
def test_六类映射逐条对表(tool, expected):
    assert item_class(tool) == expected


@pytest.mark.parametrize(
    ("tool", "expected"),
    [
        ("Read", "other"),  # 未入表:归 other,后续版本再收编
        ("TodoWrite", "other"),
        ("mcp__zhipu__webReader", "other"),
        ("SomeFutureTool", "other"),
        ("", "other"),  # 空 tool(thinking/tool_result 步骤天然无工具名)
        ("   ", "other"),  # 纯空白同空
    ],
)
def test_未知与空tool归other(tool, expected):
    assert item_class(tool) == expected


def test_大小写不敏感():
    """CC 的工具名大小写偶有漂移(插件自定义工具),比对统一先 lower。"""
    assert item_class("edit") == "file_change"
    assert item_class("EXITPLANMODE") == "approval"
    assert item_class("websearch") == "search"


def test_映射表是模块级常量_可整体检视():
    """词汇表 v1 的锚点:测试与后续扩充都引用同一常量,不许散落 if-else。"""
    assert isinstance(ITEM_CLASSES, dict)
    # 每个已知工具都落六类之一,值域封闭(前端按此分级渲染)
    valid = {"file_change", "command_execution", "subagent", "approval", "search", "other"}
    assert set(ITEM_CLASSES.values()) <= valid
    # 键已小写化:item_class 查表不再二次 lower 也能命中
    assert all(k == k.lower() for k in ITEM_CLASSES)
