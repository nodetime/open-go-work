"""飞书 IM 域门面:组装根只从这里 import。

扫码创建机器人(OAuth 设备授权)-> 长连接收事件(无需公网回调)-> 接入现有 IM 主链路。
设计见 docs/specs/2026-12-11-feishu-im-domain-design.md。
"""

from modules.feishu.api.routes import router as feishu_router  # noqa: F401
from modules.feishu.application.inbound_service import FeishuInboundService  # noqa: F401
from modules.feishu.application.replier import FeishuReplier  # noqa: F401
from modules.feishu.application.service import FeishuService  # noqa: F401
from modules.feishu.infrastructure.gateway import (  # noqa: F401
    FeishuGateway,
    LarkRegistrationRunner,
    check_credentials,
    silent_sample_ogg,
)
from modules.feishu.infrastructure.store import SqliteFeishuStore  # noqa: F401
