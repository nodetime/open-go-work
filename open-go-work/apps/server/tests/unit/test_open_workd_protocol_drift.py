"""漂移检查:schema 重新生成的结果必须与已提交的 protocol_gen.py 逐字节一致。"""
import subprocess
import sys
from pathlib import Path

SERVER_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = SERVER_ROOT / "scripts/gen_open_workd_protocol.py"
COMMITTED = SERVER_ROOT / "src/modules/open_workd/domain/protocol_gen.py"


def test_should_match_committed_file_when_regenerating_from_schema(tmp_path: Path) -> None:
    regenerated = tmp_path / "protocol_gen.py"
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--output", str(regenerated)],
        capture_output=True, text=True, check=False, cwd=SERVER_ROOT,
    )
    assert result.returncode == 0, result.stderr
    assert regenerated.read_bytes() == COMMITTED.read_bytes(), (
        "protocol_gen.py 与 schema 不一致,请运行: uv run python scripts/gen_open_workd_protocol.py"
    )
