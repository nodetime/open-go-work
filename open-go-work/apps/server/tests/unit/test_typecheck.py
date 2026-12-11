"""类型门禁(L2):mypy 在端口形状与组装根接线上必须零错。

第一层锁是 AST 契约测试(import 方向);本文件是第二层——形状锁:
Protocol 声明的契约由 mypy 静态执法。负例证明「锁真的会锁」:
错形状注入必须被拦下,否则这层门禁形同虚设。
"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]  # apps/server


def _mypy(*targets: str) -> subprocess.CompletedProcess:
    # 300s:CI 2 核上 xdist 并行抢核时 mypy 全仓实跑 2 分钟以上,
    # 120s 会假超时(2026-12-11 复刻环境实测:独跑 38s,并行下超 120s)
    return subprocess.run(
        [sys.executable, "-m", "mypy", "--config-file", str(ROOT / "mypy.ini"), *targets],
        capture_output=True, text=True, cwd=ROOT, timeout=300,
    )


def test_端口与接线_mypy零错():
    r = _mypy()
    assert r.returncode == 0, f"mypy 报错:\n{r.stdout}{r.stderr}"


def test_门禁有效_错形状注入必须被拦(tmp_path):
    bad = tmp_path / "bad_wiring.py"
    bad.write_text(
        "from application.pw_service import PwService\n"
        "\n"
        "class Wrong:\n"      # 缺 PwRuntime 全部方法
        "    pass\n"
        "\n"
        "svc = PwService(Wrong())\n",
        encoding="utf-8",
    )
    r = _mypy(str(bad))
    assert r.returncode != 0, "错形状注入未被拦截,门禁失效!"
    assert "PwRuntime" in r.stdout, r.stdout  # 报的是端口不匹配,而非无关错误
