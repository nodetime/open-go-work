"""隧道上游的 httpx 实现:收到响应头即返回,响应体按到达逐块读出(SSE 不缓冲)。"""
from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from typing import Final

import httpx

from modules.open_workd.domain.ports import TunnelUpstreamError

CONNECT_TIMEOUT_SECONDS: Final = 10.0
# 读超时覆盖审批 long-poll(105s)与模型长思考的静默间隔
READ_TIMEOUT_SECONDS: Final = 600.0
WRITE_TIMEOUT_SECONDS: Final = 60.0


class _HttpxResponse:
    def __init__(self, client: httpx.AsyncClient, response: httpx.Response) -> None:
        self._client = client
        self._response = response
        self.status = response.status_code
        self.headers: Mapping[str, str] = dict(response.headers)

    async def chunks(self) -> AsyncIterator[bytes]:
        try:
            async for chunk in self._response.aiter_bytes():
                if chunk:
                    yield chunk
        except httpx.HTTPError as exc:
            raise TunnelUpstreamError(f"upstream stream failed: {type(exc).__name__}") from exc

    async def aclose(self) -> None:
        await self._response.aclose()
        await self._client.aclose()


class HttpxTunnelUpstream:
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        # 仅测试注入;生产走默认连接池
        self._transport = transport

    async def send(
        self, method: str, url: str, headers: Mapping[str, str], body: bytes
    ) -> _HttpxResponse:
        timeout = httpx.Timeout(
            connect=CONNECT_TIMEOUT_SECONDS,
            read=READ_TIMEOUT_SECONDS,
            write=WRITE_TIMEOUT_SECONDS,
            pool=CONNECT_TIMEOUT_SECONDS,
        )
        client = httpx.AsyncClient(
            timeout=timeout, follow_redirects=False, transport=self._transport)
        try:
            request = client.build_request(method, url, headers=dict(headers), content=body)
            response = await client.send(request, stream=True)
        except httpx.HTTPError as exc:
            await client.aclose()
            # 异常文本可能含 URL 查询串,只记类型
            raise TunnelUpstreamError(f"upstream unreachable: {type(exc).__name__}") from exc
        return _HttpxResponse(client, response)
