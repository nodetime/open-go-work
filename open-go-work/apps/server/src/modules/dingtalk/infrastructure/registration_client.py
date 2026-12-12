"""扫码创建机器人应用的 HTTP 客户端(设备授权三步:init / begin / poll)。

协议出处:官方生态连接器 dingtalk-openclaw-connector 的 device-auth.ts,已对真实服务端验证。
钉钉官方文档未公开该接口,以后若变动,改动只会落在本文件。
"""

from __future__ import annotations

from typing import Any

import httpx

from modules.dingtalk.domain.registration import PollResult, RegistrationTicket

REGISTRATION_BASE = "https://oapi.dingtalk.com"
SOURCE = "open-go-work"  # 自报家门,实测被接受;不冒用别家产品的标识
TIMEOUT_SEC = 15.0
DEFAULT_EXPIRES = 7200
DEFAULT_INTERVAL = 3
_KNOWN_STATUS = ("WAITING", "SUCCESS", "FAIL", "EXPIRED")


class HttpRegistrationClient:
    def __init__(
        self,
        *,
        http: httpx.AsyncClient | None = None,
        base_url: str = REGISTRATION_BASE,
        source: str = SOURCE,
    ) -> None:
        self._http = http or httpx.AsyncClient(timeout=TIMEOUT_SEC)
        self._base = base_url.rstrip("/")
        self._source = source

    async def _post(self, action: str, body: dict[str, Any]) -> dict[str, Any]:
        resp = await self._http.post(f"{self._base}/app/registration/{action}", json=body)
        data: dict[str, Any] = resp.json()
        if data.get("errcode") != 0:
            raise RuntimeError(
                f"钉钉扫码接口 {action} 失败:{data.get('errmsg') or 'unknown'}"
                f"(errcode={data.get('errcode')})"
            )
        return data

    async def begin(self) -> RegistrationTicket:
        nonce = str((await self._post("init", {"source": self._source})).get("nonce") or "")
        if not nonce:
            raise RuntimeError("钉钉扫码接口 init 没有返回 nonce")
        data = await self._post("begin", {"nonce": nonce})
        device_code = str(data.get("device_code") or "")
        url = str(data.get("verification_uri_complete") or "")
        if not device_code or not url:
            raise RuntimeError("钉钉扫码接口 begin 缺少 device_code 或二维码链接")
        return RegistrationTicket(
            device_code=device_code,
            verification_uri_complete=url,
            expires_in=int(data.get("expires_in") or DEFAULT_EXPIRES),
            interval=int(data.get("interval") or DEFAULT_INTERVAL),
        )

    async def poll(self, device_code: str) -> PollResult:
        data = await self._post("poll", {"device_code": device_code})
        status = str(data.get("status") or "").upper()
        return PollResult(
            status=status if status in _KNOWN_STATUS else "UNKNOWN",
            client_id=str(data.get("client_id") or ""),
            client_secret=str(data.get("client_secret") or ""),
            fail_reason=str(data.get("fail_reason") or ""),
        )
