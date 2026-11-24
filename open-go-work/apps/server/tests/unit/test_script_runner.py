"""受控脚本执行器:白名单/穿越拒止/执行语义。"""
from pathlib import Path

import pytest

from infrastructure.script_runner import ScriptExecutionError, SubprocessScriptRunner


@pytest.fixture()
def root(tmp_path: Path) -> Path:
    (tmp_path / "hello.py").write_text(
        '"""示例脚本:打印一行。"""\nprint("hello from script")\n', encoding="utf-8"
    )
    (tmp_path / "boom.py").write_text(
        '"""必崩脚本。"""\nimport sys; sys.exit(3)\n', encoding="utf-8"
    )
    (tmp_path / "job.sh").write_text('echo from bash\n', encoding="utf-8")
    return tmp_path


def test_清单_带文档行(root: Path):
    items = {s["name"]: s["doc"] for s in SubprocessScriptRunner(root).list()}
    assert items["hello.py"] == "示例脚本:打印一行。"
    assert "boom.py" in items and "job.sh" in items


def test_穿越与非法名拒止(root: Path):
    r = SubprocessScriptRunner(root)
    for bad in ("../etc/passwd", "a/b.py", "no_ext", ".hidden.py", "run.exe", ""):
        with pytest.raises(ScriptExecutionError):
            r.resolve(bad)
    with pytest.raises(ScriptExecutionError):
        r.resolve("ghost.py")  # 名字合法但不存在


async def test_执行py脚本_输出进结果(root: Path):
    out = await SubprocessScriptRunner(root).run("hello.py")
    assert "hello from script" in out


async def test_执行sh脚本(root: Path):
    out = await SubprocessScriptRunner(root).run("job.sh")
    assert "from bash" in out


async def test_非零退出码_报错带尾部输出(root: Path):
    with pytest.raises(ScriptExecutionError, match="退出码 3"):
        await SubprocessScriptRunner(root).run("boom.py")


async def test_超时硬杀(root: Path):
    (root / "slow.py").write_text("import time; time.sleep(5)\n", encoding="utf-8")
    with pytest.raises(ScriptExecutionError, match="超时"):
        await SubprocessScriptRunner(root, timeout=1).run("slow.py")
