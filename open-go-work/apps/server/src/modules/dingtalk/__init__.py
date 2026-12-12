"""钉钉 IM 域门面:组装根只从这里 import。

扫码创建机器人应用(设备授权)-> Stream 长连接收事件(无需公网回调)-> 接入现有 IM 主链路。
设计见 docs/specs/2026-12-12-dingtalk-im-domain-design.md。
"""

from modules.dingtalk.api.routes import router as dingtalk_router  # noqa: F401
from modules.dingtalk.application.inbound_service import DingtalkInboundService  # noqa: F401
from modules.dingtalk.application.replier import DingtalkReplier  # noqa: F401
from modules.dingtalk.application.service import DingtalkService  # noqa: F401
from modules.dingtalk.infrastructure.gateway import DingtalkGateway, check_credentials  # noqa: F401
from modules.dingtalk.infrastructure.registration_client import HttpRegistrationClient  # noqa: F401
from modules.dingtalk.infrastructure.store import SqliteDingtalkStore  # noqa: F401
