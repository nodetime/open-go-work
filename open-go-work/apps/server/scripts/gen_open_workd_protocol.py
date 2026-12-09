"""由 open-workd 协议 JSON Schema 生成服务端 pydantic v2 模型。

用法(在 apps/server 下):
    uv run python scripts/gen_open_workd_protocol.py [--output PATH]

Why 走 JSON Schema:协议单一来源是 TS 侧 zod,Python 侧只消费导出的 schema,
避免两份手写模型漂移;漂移由 tests/unit/test_open_workd_protocol_drift.py 守住。
"""
import argparse
import subprocess
import sys
import tempfile
from pathlib import Path

SERVER_ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = SERVER_ROOT / "../../packages/open-workd-protocol/schema/open-workd-protocol.schema.json"
DEFAULT_OUTPUT = SERVER_ROOT / "src/modules/open_workd/domain/protocol_gen.py"
GEN_COMMAND = "uv run python scripts/gen_open_workd_protocol.py"
FILE_HEADER = (
    "# 生成文件,勿手改。\n"
    f"# 生成命令(apps/server 下): {GEN_COMMAND}\n"
    "# 来源: packages/open-workd-protocol/schema/open-workd-protocol.schema.json"
)


def build_command(output: Path) -> list[str]:
    return [
        # date-time 的 pattern 在 pydantic 的 AwareDatetime 上无法表达,但 format 已保证格式,
        # 该警告是预期噪声,过滤以免淹没真问题。
        sys.executable, "-W", "ignore:Pydantic does not take pattern:UserWarning",
        "-m", "datamodel_code_generator",
        "--input", str(SCHEMA_PATH.resolve()),
        "--input-file-type", "jsonschema",
        "--output", str(output),
        "--output-model-type", "pydantic_v2.BaseModel",
        "--target-python-version", "3.12",
        "--disable-timestamp",
        "--use-annotated",
        "--field-constraints",
        "--formatters", "builtin",
        "--custom-file-header", FILE_HEADER,
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    # Why 先生成到临时目录:格式化器会按输出路径向上查找 pyproject 的行宽配置,
    # 直接写目标路径会让「已提交」与「临时目录重生成」的折行不同,破坏确定性。
    with tempfile.TemporaryDirectory() as scratch:
        generated = Path(scratch) / "protocol_gen.py"
        returncode = subprocess.run(build_command(generated), check=False).returncode
        if returncode != 0:
            return returncode
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_bytes(generated.read_bytes())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
