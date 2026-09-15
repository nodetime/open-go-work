"""iLink 桥接(基础设施):登录流程、bot 常驻线程、SDK 消息适配为领域值对象。

线程模型:WeixinBot 的同步长轮询跑在 daemon 线程;on_message 里把 SDK 对象
适配为 domain.InboundMessage(值对象),再投递到 asyncio 队列。回复能力由
IlinkReplier(Replier 端口实现)承担,只依赖值对象字段,不回传 SDK 对象。
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import threading
import time
from typing import Any

from weixin_ilink import WeixinBot
from weixin_ilink import login as ilink_login

from application.ports import ContactStore
from config import Settings
from domain.message import InboundMessage

LOG = logging.getLogger(__name__)

STATE_IDLE = "idle"
STATE_LOGIN_WAIT = "login_wait"
STATE_LOGIN_SCANNED = "login_scanned"
STATE_RUNNING = "running"
STATE_ERROR = "error"


class IlinkReplier:
    """Replier 端口实现:经当前 bot 实例回复(bot 未上线时抛错,由用例归为 failed)。"""

    def __init__(self, bridge: Bridge) -> None:
        self._bridge = bridge

    async def typing(self, msg: InboundMessage) -> None:
        bot = self._bridge.require_bot()
        await asyncio.to_thread(bot.send_typing, msg.sender, context_token=msg.context_token)

    async def reply(self, msg: InboundMessage, text: str) -> None:
        bot = self._bridge.require_bot()
        await asyncio.to_thread(
            bot.send_markdown, msg.sender, text, context_token=msg.context_token
        )


class Bridge:
    def __init__(
        self,
        settings: Settings,
        loop: asyncio.AbstractEventLoop,
        contacts: ContactStore | None = None,
    ) -> None:
        self.s = settings
        self.loop = loop
        self._contacts = contacts
        self.queue: asyncio.Queue[InboundMessage] = asyncio.Queue(maxsize=100)
        self.bot: WeixinBot | None = None
        self.state = STATE_IDLE
        self.qrcode_url: str | None = None
        self.last_error: str | None = None
        self.last_message_at: float | None = None
        self.stats = {"received": 0, "replied": 0, "failed": 0}
        self.started_at = time.time()
        self._lock = threading.Lock()

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------
    def boot(self) -> None:
        if self.s.creds_file.exists():
            self._start_bot()
        else:
            self._set(STATE_IDLE, note="未找到凭据,请 POST /api/login/start 扫码登录")

    def logout(self) -> dict[str, Any]:
        """换绑:停 bot、清凭据与游标,回到 idle;会话由路由层另清。"""
        with self._lock:
            if self.state in (STATE_LOGIN_WAIT, STATE_LOGIN_SCANNED):
                return {"ok": False, "msg": "登录流程进行中,请等它结束或刷新页面重试"}
        if self.bot is not None:
            with contextlib.suppress(Exception):
                self.bot.stop()  # 让 messages() 迭代器自然退出
        self.bot = None
        self.qrcode_url = None
        self.last_error = None
        self.stats = {"received": 0, "replied": 0, "failed": 0}
        for p in (
            self.s.creds_file,
            self.s.creds_file.with_suffix(self.s.creds_file.suffix + ".sync"),
        ):
            with contextlib.suppress(FileNotFoundError):
                p.unlink()
        self._set(STATE_IDLE)
        return {"ok": True, "msg": "已解绑。请重新扫码:POST /api/login/start 后访问 /login"}

    def start_login(self) -> dict[str, Any]:
        with self._lock:
            if self.state in (STATE_LOGIN_WAIT, STATE_LOGIN_SCANNED):
                return {"ok": False, "msg": "登录流程进行中"}
        threading.Thread(target=self._login_thread, daemon=True, name="ilink-login").start()
        return {"ok": True, "msg": "登录流程已启动,请访问 /login 扫码"}

    def _login_thread(self) -> None:
        try:
            self.qrcode_url = None
            self._set(STATE_LOGIN_WAIT)
            self.s.creds_file.parent.mkdir(parents=True, exist_ok=True)
            ilink_login(
                on_qrcode=lambda url: setattr(self, "qrcode_url", url),
                on_status_change=self._on_login_status,
                save_to=str(self.s.creds_file),
            )
            self._start_bot()
        except Exception as e:
            self._set(STATE_ERROR, note=str(e))

    def _on_login_status(self, s: str) -> None:
        if s == "scanned":
            self._set(STATE_LOGIN_SCANNED)

    def _start_bot(self) -> None:
        try:
            bot = WeixinBot(credentials_file=str(self.s.creds_file))
            self.bot = bot
            self._set(STATE_RUNNING)  # 先置位再起线程,避免线程崩溃后被覆盖
            threading.Thread(target=self._bot_loop, daemon=True, name="weixin-bot").start()
        except Exception as e:
            self._set(STATE_ERROR, note=str(e))

    def _bot_loop(self) -> None:
        """不走 bot.run():它注册 signal 处理器仅主线程可用;直接迭代分发。"""
        assert self.bot is not None
        try:
            for sdk_msg in self.bot.messages():
                self._on_message(sdk_msg)
        except Exception as e:
            self._set(STATE_ERROR, note=f"bot 退出: {e}")

    # ------------------------------------------------------------------
    # 适配层:SDK 消息 -> 领域值对象
    # ------------------------------------------------------------------
    def _on_message(self, sdk_msg: Any) -> None:
        text = sdk_msg.text
        if not text:
            return  # 纯图片/文件/无转写语音等:无文本可处理
        # 探测:协议原文里若有昵称类字段,后续可作备注默认值
        with contextlib.suppress(Exception):
            LOG.info(
                "ilink raw_message: %s",
                json.dumps(sdk_msg.raw_message, ensure_ascii=False, default=str)[:800],
            )
        # TODO(群聊实测): iLink 群消息的 from_user/room 语义待真机验证后补齐
        sender = sdk_msg.from_user
        if self._contacts and sdk_msg.context_token:
            # token 随每条消息刷新落库:SDK 内存缓存重启即丢,库是自愈来源
            self._contacts.save_token(sender, sdk_msg.context_token)
        msg = InboundMessage(
            is_voice=bool(getattr(sdk_msg, "is_voice", False)),
            sender=sender,
            text=sdk_msg.text.strip(),
            context_token=sdk_msg.context_token or "",
            sender_name=self._contacts.get_name(sender) if self._contacts else "",
        )
        self.stats["received"] += 1
        self.last_message_at = time.time()
        with contextlib.suppress(Exception):  # 队列满等异常直接丢弃,保活优先
            self.loop.call_soon_threadsafe(self.queue.put_nowait, msg)

    # ------------------------------------------------------------------
    # 管理面
    # ------------------------------------------------------------------
    def require_bot(self) -> WeixinBot:
        if self.bot is None:
            raise RuntimeError("bot 未启动")
        return self.bot

    def send_text(self, to: str, text: str) -> None:
        """主动发送:token 优先取库(SDK 内存缓存重启即丢,库可自愈)。"""
        token = self._contacts.get_token(to) if self._contacts else ""
        self.require_bot().send_text(to, text, context_token=token or None)

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "state": self.state,
                "logged_in": self.bot is not None,
                "qrcode_url": (
                    self.qrcode_url
                    if self.state in (STATE_LOGIN_WAIT, STATE_LOGIN_SCANNED)
                    else None
                ),
                "last_error": self.last_error,
                "last_message_at": self.last_message_at,
                "stats": dict(self.stats),
                "queue_size": self.queue.qsize(),
                "uptime_sec": round(time.time() - self.started_at, 1),
                "creds_file": str(self.s.creds_file),
            }

    def _set(self, state: str, *, note: str | None = None) -> None:
        with self._lock:
            self.state = state
            if state == STATE_ERROR and note:
                self.last_error = note
