"""IM 渠道装配(微信 + 飞书 + 钉钉):入站队列、归属认领、语音识别链、回复路由、主动发送路由。

从 main.py 的 lifespan 里抽出:装配本身不含业务逻辑,只负责把各渠道的端口接到同一条 IM 主链路上。
"""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Any

from application.ledgered_replier import LedgeredReplier
from infrastructure.ilink_bridge import IlinkReplier


@dataclass(frozen=True, slots=True)
class ImBundle:
    feishu_service: Any
    dingtalk_service: Any
    sender_router: Any
    replier: Any


def build_im(*, settings: Any, engine: Any, bridge: Any, projects: Any, ledger: Any) -> ImBundle:
    # 多渠道回复:按入站消息的 channel 分发,各渠道回复器各自包交付回执(账本 channel 字段天然正确)
    from application.routing_replier import RoutingReplier
    from modules.feishu import (
        FeishuGateway,
        FeishuInboundService,
        FeishuReplier,
        FeishuService,
        LarkRegistrationRunner,
        SqliteFeishuStore,
        check_credentials,
        silent_sample_ogg,
    )

    _loop = asyncio.get_running_loop()
    feishu_store = SqliteFeishuStore(engine)

    from application.im_claim import ImClaimer

    _claimer = ImClaimer(projects)
    _im_claim = _claimer.claim

    def _im_emit(m) -> None:
        _claimer.observe(m)  # 采集会话类型/群名,IM 页展示用;只在资料变化时写库
        try:
            bridge.queue.put_nowait(m)  # 与微信共用入站队列:后面的聚合/分道/执行全部复用
        except asyncio.QueueFull:
            logging.getLogger(__name__).warning(
                "入站队列已满,丢弃 %s 消息 sender=%s", m.channel, m.sender)

    from application.speech import make_stt_chain
    from infrastructure import cred_store
    from infrastructure.stt_openai import OpenAICompatTranscriber

    def _feishu_native_stt(audio: bytes) -> str:
        transport = feishu_service.transport()
        if transport is None:
            raise RuntimeError("飞书未连接")
        return str(transport.transcribe(audio))

    # 语音识别配置的兜底值来自 .env(OGW_STT_*);凭证中心里的同名凭证优先,且每次调用现取,
    # 改完无需重启。第三方没配(或配不全)就只用飞书自带(免费版租户额度为 0)。
    _stt_defaults = {
        "OGW_STT_BASE_URL": settings.stt_base_url,
        "OGW_STT_API_KEY": settings.stt_api_key,
        "OGW_STT_MODEL": settings.stt_model,
        "OGW_STT_LANGUAGE": settings.stt_language,
    }
    _stt_chain = make_stt_chain(
        lambda key: cred_store.resolve_env(key, _stt_defaults.get(key, "")),
        lambda base_url, api_key, model, language: OpenAICompatTranscriber(
            base_url=base_url, api_key=api_key, model=model, language=language),
        _feishu_native_stt,
    )

    feishu_inbound = FeishuInboundService(
        get_binding=feishu_store.get,
        get_transport=lambda: feishu_service.transport(),
        emit=_im_emit,
        claim_ownership=_im_claim,
        upload_root=settings.upload_root,
        clock=time.time,
        transcriber=_stt_chain,
    )
    feishu_gateway = FeishuGateway(loop=_loop, handler=feishu_inbound.handle)
    feishu_service = FeishuService(
        store=feishu_store,
        runner=LarkRegistrationRunner(),
        gateway=feishu_gateway,
        loop=_loop,
        credential_checker=check_credentials,
        transcriber=_stt_chain,
        sample_audio=silent_sample_ogg,
    )
    from application.routing_sender import RoutingSender

    # 钉钉:同一套 IM 主链路(入站队列/归属认领/回复路由),钉钉的 Stream 与开放接口全异步
    from modules.dingtalk import (
        DingtalkGateway,
        DingtalkInboundService,
        DingtalkReplier,
        DingtalkService,
        HttpRegistrationClient,
        SqliteDingtalkStore,
    )
    from modules.dingtalk import check_credentials as dingtalk_check_credentials

    dingtalk_store = SqliteDingtalkStore(engine)
    dingtalk_inbound = DingtalkInboundService(
        get_binding=dingtalk_store.get,
        get_transport=lambda: dingtalk_service.transport(),
        emit=_im_emit,
        claim_ownership=_im_claim,
        upload_root=settings.upload_root,
        clock=time.time,
    )
    dingtalk_gateway = DingtalkGateway(handler=dingtalk_inbound.handle)
    dingtalk_service = DingtalkService(
        store=dingtalk_store,
        registration_client=HttpRegistrationClient(),
        gateway=dingtalk_gateway,
        credential_checker=dingtalk_check_credentials,
    )

    from application.sync_bridge import SyncTransportBridge

    _dingtalk_sync = SyncTransportBridge(lambda: dingtalk_service.transport(), _loop, "钉钉")
    sender_router = RoutingSender(  # 主动出站(补告/交付文件):按会话号所属渠道路由
        wechat_text=lambda to, text: bridge.send_text(to, text),
        wechat_file=lambda to, path: bridge.send_file(to, path),
        transports={
            "feishu": lambda: feishu_service.transport(),
            "dingtalk": lambda: _dingtalk_sync if dingtalk_service.transport() else None,
        },
    )
    replier = RoutingReplier(
        {
            "ilink": LedgeredReplier(IlinkReplier(bridge), ledger),
            "feishu": LedgeredReplier(FeishuReplier(lambda: feishu_service.transport()), ledger),
            "dingtalk": LedgeredReplier(
                DingtalkReplier(lambda: dingtalk_service.transport()), ledger
            ),
        }
    )

    return ImBundle(
        feishu_service=feishu_service,
        dingtalk_service=dingtalk_service,
        sender_router=sender_router,
        replier=replier,
    )
