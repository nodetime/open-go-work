"""交付文件推送按会话渠道发:file_sender 收到原会话号(如 feishu:<chat_id>),由路由选通道。"""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

from application.process_message import ProcessMessage
from domain.message import InboundMessage


def _use_case(sent: list[tuple[str, Path]]) -> ProcessMessage:
    uc = object.__new__(ProcessMessage)  # 只测 _push_deliver_files:免装配整条依赖链
    uc._file_sender = lambda to, path: sent.append((to, path))  # type: ignore[attr-defined]

    async def quietly(msg: InboundMessage, text: str) -> None:
        return None

    uc._reply_quietly = quietly  # type: ignore[method-assign,attr-defined]
    return uc


def _project(tmp_path: Path) -> SimpleNamespace:
    deliver = tmp_path / "deliver"
    deliver.mkdir()
    (deliver / "报告.md").write_text("x", encoding="utf-8")
    return SimpleNamespace(cwd=str(tmp_path), node_id=None, name="p")


async def test_should_push_deliver_files_for_wechat_sender(tmp_path: Path) -> None:
    sent: list[tuple[str, Path]] = []
    started = datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=5)
    msg = InboundMessage(sender="wx_user", text="x", context_token="t")
    await _use_case(sent)._push_deliver_files(msg, _project(tmp_path), "见 报告.md", started)
    assert [s[0] for s in sent] == ["wx_user"]


async def test_should_hand_feishu_session_key_to_the_channel_aware_sender(tmp_path: Path) -> None:
    sent: list[tuple[str, Path]] = []
    started = datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=5)
    msg = InboundMessage(sender="feishu:oc_1", text="x", context_token="om_1", channel="feishu")
    await _use_case(sent)._push_deliver_files(msg, _project(tmp_path), "见 报告.md", started)
    assert [s[0] for s in sent] == ["feishu:oc_1"]
