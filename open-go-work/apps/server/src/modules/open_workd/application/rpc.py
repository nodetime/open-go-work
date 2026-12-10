"""JSON-RPC 2.0 编码辅助:统一经生成模型序列化,避免手写报文形状。"""
from __future__ import annotations

from typing import Any, Final

from modules.open_workd.domain.protocol_gen import (
    Error,
    ErrorResponse,
    Id,
    Notification,
    Request,
    SuccessResponse,
)

JSONRPC_VERSION: Final = "2.0"
ERROR_PARSE: Final = -32700
ERROR_INVALID_REQUEST: Final = -32600
ERROR_METHOD_NOT_FOUND: Final = -32601
ERROR_INVALID_PARAMS: Final = -32602
ERROR_INTERNAL: Final = -32603


class RpcFailure(Exception):
    """方法处理器抛出,由会话循环转成 error 响应;close=True 时响应后关闭连接。"""

    def __init__(self, code: int, message: str, *, close: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.close = close


def encode_request(request_id: str, method: str, params: dict[str, Any]) -> str:
    return Request(
        jsonrpc=JSONRPC_VERSION, id=request_id, method=method, params=params
    ).model_dump_json()


def encode_notification(method: str, params: dict[str, Any]) -> str:
    return Notification(jsonrpc=JSONRPC_VERSION, method=method, params=params).model_dump_json()


def encode_success(request_id: str, result: Any) -> str:
    return SuccessResponse(jsonrpc=JSONRPC_VERSION, id=request_id, result=result).model_dump_json()


def encode_error(request_id: str | None, code: int, message: str) -> str:
    response = ErrorResponse(
        jsonrpc=JSONRPC_VERSION,
        id=Id(root=request_id) if request_id is not None else None,
        error=Error(code=code, message=message),
    )
    # exclude_unset:error.data 未设置则不出现;id=None 显式设置,保留为 null
    return response.model_dump_json(exclude_unset=True)
