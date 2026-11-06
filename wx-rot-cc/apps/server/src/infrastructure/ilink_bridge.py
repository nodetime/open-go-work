"""iLink 桥接(基础设施):登录流程、bot 常驻线程、SDK 消息适配为领域值对象。

线程模型:WeixinBot 的同步长轮询跑在 daemon 线程;on_message 里把 SDK 对象
适配为 domain.InboundMessage(值对象),再投递到 asyncio 队列。回复能力由
IlinkReplier(Replier 端口实现)承担,只依赖值对象字段,不回传 SDK 对象。
"""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import re
import threading
import time
from pathlib import Path
from typing import Any

from weixin_ilink import WeixinBot
from weixin_ilink import login as ilink_login

from application.ports import ContactStore
from tracectx import gen_trace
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

    channel = "ilink"  # 渠道身份:交付回执按此落账(未来飞书/企微同类自报)

    def __init__(self, bridge: Bridge) -> None:
        self._bridge = bridge

    async def typing(self, msg: InboundMessage) -> None:
        bot = self._bridge.require_bot()
        await asyncio.to_thread(bot.send_typing, msg.sender, context_token=msg.context_token)

    async def reply(self, msg: InboundMessage, text: str) -> None:
        bot = self._bridge.require_bot()
        await asyncio.to_thread(
            bot.send_markdown, msg.sender, linkable_markdown(text),
            context_token=msg.context_token,
        )


# ---------------------------------------------------------------- 出站链接可点化
# 背景(2026-10-17 用户实报):markdown 通道里 ``` 包裹的 URL 渲染成代码块,
# 微信只给复制不给点击;独立行裸 ASCII 链接也未必自动可点。
# 约定:凡 ASCII 链接一律以 [url](url) 可点形态送出;非 ASCII(如中文路径)
# 链接微信本就不可点,保持原样可复制。
_ASCII_URL_LINE = re.compile(r"^\s*(https?://[!-~]+)\s*$")
_FENCED_URLS = re.compile(
    r"```[a-zA-Z0-9]*[ \t]*\n((?:[ \t]*https?://[!-~]+[ \t]*\n?)+)\n?```"
)


def linkable_markdown(text: str) -> str:
    """出站防御:拆开只装链接的代码块;独立行 ASCII 裸链接转 [url](url)。

    栅栏感知:栅栏(```)内的内容一律原样——代码块里的链接语法
    只会显示成字面文本。真代码块、句中链接、既有 [x](y) 语法不动。
    """

    def _unwrap(m: "re.Match[str]") -> str:
        return "\n".join(l.strip() for l in m.group(1).splitlines() if l.strip())

    text = _FENCED_URLS.sub(_unwrap, text)
    lines = []
    in_fence = False
    for line in text.split("\n"):
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            lines.append(line)
            continue
        m = None if in_fence else _ASCII_URL_LINE.match(line)
        lines.append(f"[{m.group(1)}]({m.group(1)})" if m else line)
    return "\n".join(lines)


class Bridge:
    def __init__(
        self,
        settings: Settings,
        loop: asyncio.AbstractEventLoop,
        contacts: ContactStore | None = None,
        attach_mirror=None,  # ADR-009 附件 OSS 镜像(可选,未注入则不双写)
    ) -> None:
        self.s = settings
        self._mirror = attach_mirror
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
        """不走 bot.run():它注册 signal 处理器仅主线程可用;直接迭代分发。

        单条消息处理异常只丢该条(P1-3):旁路写库/解析炸掉没资格杀死
        整条入站管道;只有 bot 协议层本身出错才退出循环置 error。
        """
        assert self.bot is not None
        try:
            for sdk_msg in self.bot.messages():
                try:
                    self._on_message(sdk_msg)
                except Exception as e:  # noqa: BLE001 - 单条降级,保活优先
                    self.stats["failed"] += 1
                    LOG.warning("on-message drop: %r", e)
        except Exception as e:
            self._set(STATE_ERROR, note=f"bot 退出: {e}")

    # ------------------------------------------------------------------
    # 适配层:SDK 消息 -> 领域值对象
    # ------------------------------------------------------------------
    def _on_message(self, sdk_msg: Any) -> None:
        text = sdk_msg.text
        attachment = self._save_attachment(sdk_msg)
        if attachment and not text:
            kind = "图片" if getattr(sdk_msg, "is_image", False) else "文件"
            text = f"[{kind}] 请用 Read 工具查看我发来的附件后处理"
        if not text:
            return  # 无转写语音/视频等:无文本可处理
        # 探测:协议原文里若有昵称类字段,后续可作备注默认值
        with contextlib.suppress(Exception):
            LOG.info(
                "ilink raw_message: %s",
                json.dumps(sdk_msg.raw_message, ensure_ascii=False, default=str)[:800],
            )
        # TODO(群聊实测): iLink 群消息的 from_user/room 语义待真机验证后补齐
        sender = sdk_msg.from_user
        sender_name = ""
        if self._contacts:
            # 旁路写库/读备注失败只降级不炸管道(P1-3):token 库+SDK 双源
            # 自愈,备注缺省空串——都没资格带崩消息入站。
            if sdk_msg.context_token:
                with contextlib.suppress(Exception):
                    self._contacts.save_token(sender, sdk_msg.context_token)
            with contextlib.suppress(Exception):
                sender_name = self._contacts.get_name(sender) or ""
        msg = InboundMessage(
            is_voice=bool(getattr(sdk_msg, "is_voice", False)),
            attachments=(attachment,) if attachment else (),
            sender=sender,
            text=text.strip(),
            context_token=sdk_msg.context_token or "",
            sender_name=sender_name,
            trace_id=gen_trace(),  # T2:跨线程交接走消息对象,零锁零竞态
        )
        self.stats["received"] += 1
        self.last_message_at = time.time()
        with contextlib.suppress(Exception):  # 队列满等异常直接丢弃,保活优先
            self.loop.call_soon_threadsafe(self.queue.put_nowait, msg)

    _MAX_ATTACHMENT = 20 * 1024 * 1024

    def _save_attachment(self, sdk_msg: Any) -> str | None:
        """图片/文件经 SDK 下载解密落盘;失败或超限返回 None(消息继续走纯文本)。"""
        is_image = bool(getattr(sdk_msg, "is_image", False))
        is_file = bool(getattr(sdk_msg, "is_file", False))
        if not (is_image or is_file):
            return None
        try:
            sender_dir = hashlib.md5(sdk_msg.from_user.encode()).hexdigest()[:12]
            name = Path(getattr(sdk_msg, "file_name", "") or "").name or (
                "image.png" if is_image else "file.bin"
            )
            name = re.sub(r"[^\w.\-一-鿿]", "_", name)[:60]
            dest = (self.s.upload_root / sender_dir / f"{int(time.time() * 1000)}_{name}").resolve()
            dest.parent.mkdir(parents=True, exist_ok=True)
            saved = Path(sdk_msg.save(dest))
            if saved.stat().st_size > self._MAX_ATTACHMENT:
                saved.unlink(missing_ok=True)
                LOG.warning("附件超限丢弃: %s", saved)
                return None
            if is_image:  # 按魔数修正扩展名,微信图片常见 jpg 误命名
                head = saved.read_bytes()[:4]
                if head[:3] == b"\xff\xd8\xff":
                    want = ".jpg"
                elif head[:4] == b"\x89PNG":
                    want = ".png"
                else:
                    want = saved.suffix or ".png"
                if saved.suffix.lower() != want:
                    renamed = saved.with_suffix(want)
                    saved.rename(renamed)
                    saved = renamed
            local = saved.resolve()  # 绝对路径:CC 的 cwd 与服务进程不同,相对路径会错位
            if self._mirror is not None:  # ADR-009:异步镜像 OSS(30 天),失败不阻塞
                # 本函数跑在 SDK 长轮询线程(无事件循环),create_task 会炸
                # ——回主 loop 调度(与下方 queue 入队同款线程安全姿势)
                self.loop.call_soon_threadsafe(
                    lambda: self._mirror.spawn_push(
                        local, root=self.s.upload_root, tag="wx"))
            return str(local)
        except Exception as e:  # CDN 超时/解密失败等:丢附件不丢消息流
            LOG.warning("附件下载失败: %s", e)
            return None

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
        # 审计:iLink 网关可能静默丢包(HTTP 层无异常、微信未达),
        # 至少留时间线可查(10-05 早报两条全丢,靠它定位)。
        LOG.info("wx-send audit: to=%s chars=%d", to, len(text))

    def send_file(self, to: str, path: Path, caption: str | None = None) -> None:
        """发文件(图片/视频/语音同族,走 iLink CDN 加密上传通道)。

        SDK 内部:md5 → AES-128 密钥 → getUploadUrl(FILE=3) → 加密上传
        CDN → file_item 消息。审计与 send_text 同源(静默丢包可查)。
        """
        token = self._contacts.get_token(to) if self._contacts else ""
        self.require_bot().send_file(
            to, path, file_name=path.name, caption=caption,
            context_token=token or None)
        LOG.info("wx-send audit: to=%s file=%s bytes=%d",
                 to, path.name, path.stat().st_size if path.exists() else -1)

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
