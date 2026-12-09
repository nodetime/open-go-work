"""workd 域门面:组装根只从这里 import。

控制面侧的节点注册与长连接:启动令牌 -> 注册 -> ed25519 握手 -> JSON-RPC。
协议模型来自 domain/protocol_gen.py(由 JSON Schema 生成,勿手写副本)。
"""
from modules.workd.api.routes import router as workd_router  # noqa: F401
from modules.workd.application.workd_service import WorkdService  # noqa: F401
from modules.workd.infrastructure.workd_store import SqliteWorkdStore  # noqa: F401
