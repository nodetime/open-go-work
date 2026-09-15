"""核心用例:处理一条入站微信消息。

编排 = 过滤 -> 入站落账 -> typing -> 调 Claude -> 形态决策 -> (必要时)分享
-> 回复 -> 出站落账。业务规则(过滤/阈值/摘要)全部来自 domain.ReplyPolicy。
"""
from __future__ import annotations

import asyncio
import contextlib
import time

from application.ports import (
    ClaudeExecutionError,
    ClaudeResult,
    ClaudeRunner,
    ConversationStore,
    MessageLedger,
    Replier,
    Sharer,
    SkillPackStore,
)
from domain.message import InboundMessage
from domain.reply_policy import ReplyPolicy
from domain.skill_router import SkillRouter

__all__ = ["ProcessMessage"]


class ProcessMessage:
    def __init__(
        self,
        *,
        policy: ReplyPolicy,
        claude: ClaudeRunner,
        replier: Replier,
        sharer: Sharer,
        ledger: MessageLedger,
        conversations: ConversationStore,
        packs: SkillPackStore | None = None,
        router: SkillRouter | None = None,
    ) -> None:
        self._policy = policy
        self._claude = claude
        self._replier = replier
        self._sharer = sharer
        self._ledger = ledger
        self._conversations = conversations
        self._packs = packs
        self._router = router or SkillRouter()

    async def execute(self, msg: InboundMessage) -> str:
        """处理一条消息,返回终态:"replied" | "failed" | "skipped"。"""
        if not self._policy.should_process(msg.text):
            return "skipped"
        in_id = self._ledger.record_inbound(msg)
        start = time.monotonic()
        try:
            # 立即回执:消息一到就告知用户已受理,再进入耗时执行
            await self._acknowledge_quietly(msg)
            # 技能包路由:井号点名/关键词/常驻 → 本次执行要挂载的包
            owned = self._packs.packs_of(msg.sender) if self._packs else []
            selection = self._router.select(msg.text, owned)
            session_id = self._conversations.get_session(msg.sender)
            result = await self._run_with_heartbeat(
                msg, session_id, selection.prompt, selection.packs
            )
            if result.session_id:
                self._conversations.save_session(msg.sender, result.session_id)
            answer = result.text
            decision = self._policy.decide(answer)
            if decision.kind == "direct":
                text = decision.content
            else:
                url = await self._sharer.share(answer)
                text = self._compose_share_text(answer, decision.head, url)
            await self._replier.reply(msg, text)
            self._ledger.record_outbound(
                in_reply_to=in_id,
                sender=msg.sender,
                text=text,
                status="replied",
                sender_name=msg.sender_name,
                duration_sec=round(time.monotonic() - start, 2),
            )
            return "replied"
        except ClaudeExecutionError as e:
            await self._reply_quietly(msg, f"❌ {e}")
            self._record_failure(in_id, msg, start, str(e))
            return "failed"
        except Exception as e:
            await self._reply_quietly(msg, f"❌ 处理失败: {e}")
            self._record_failure(in_id, msg, start, str(e))
            return "failed"

    # -- 私有编排细节 -----------------------------------------------------
    async def _run_with_heartbeat(
        self,
        msg: InboundMessage,
        session_id: str | None,
        prompt: str,
        packs: tuple[str, ...] = (),
    ) -> ClaudeResult:
        """分片等待长任务:每个心跳间隔到点仍未完成,就推一条"还在干活"。

        超时兜底在 ClaudeRunner(wait_for 4h);此处只负责体验,不负责终止。
        prompt/ packs 来自技能路由:井号指令已剥离,选中的包随本次执行挂载。
        """
        interval = self._policy.heartbeat_interval_sec
        task = asyncio.create_task(
            self._claude.run(prompt, session_id=session_id, packs=packs)
        )
        if interval <= 0:
            return await task
        waited = 0
        while True:
            done, _ = await asyncio.wait({task}, timeout=interval)
            if done:
                return task.result()
            waited += interval
            await self._reply_quietly(msg, self._policy.heartbeat_text(waited // 60))

    async def _acknowledge_quietly(self, msg: InboundMessage) -> None:
        """立即回执"思考中":发送失败不阻断(回执是体验,处理是本职)。"""
        with contextlib.suppress(Exception):
            await self._replier.reply(msg, self._policy.thinking_ack)
        with contextlib.suppress(Exception):  # typing 指示为辅,失败同样不阻断
            await self._replier.typing(msg)

    async def _reply_quietly(self, msg: InboundMessage, text: str) -> None:
        with contextlib.suppress(Exception):  # 回复通道故障时只能落账
            await self._replier.reply(msg, text)

    def _record_failure(
        self, in_id: int, msg: InboundMessage, start: float, detail: str
    ) -> None:
        self._ledger.record_outbound(
            in_reply_to=in_id,
            sender=msg.sender,
            text=f"❌ {detail}",
            status="failed",
            sender_name=msg.sender_name,
            duration_sec=round(time.monotonic() - start, 2),
            detail=detail[:200],
        )

    def _compose_share_text(self, answer: str, head: str, url: str | None) -> str:
        if url:
            return f"{head}\n\n---\n📝 内容较长,全文见(7 天有效):\n{url}"
        return self._policy.fallback_text(answer)
