"""Langfuse 管理:tRPC 自动化(建项目/发 key/改名)+ 可用性探测。

Langfuse 非平台必开能力——未配置/离线一律优雅降级(probe False),调用方据此提示。
鉴权:admin 账号 NextAuth 登录流(csrf → credentials),session 由 httpx cookie jar
持有,过期自动重登(401 触发一次重试)。
"""
from __future__ import annotations

import logging
from typing import Any

import httpx

logger = logging.getLogger(__name__)


class LangfuseAdmin:
    """薄客户端:可用性探测 + tRPC 三个过程(建项目/发 key/改名)。"""

    def __init__(self, base_url: str, email: str, password: str,
                 org_id: str, transport: httpx.BaseTransport | None = None
                 ) -> None:
        self._base = (base_url or "").rstrip("/")
        self._email = email
        self._password = password
        self._org_id = org_id
        self._client = httpx.Client(transport=transport, timeout=15.0)
        self._logged = False

    # ---- 可用性 ---------------------------------------------------------
    def probe(self) -> bool:
        """配置齐 + web 存活。不登录(轻量);真正的登录发生在首个写操作。"""
        if not (self._base and self._email and self._password and self._org_id):
            return False
        try:
            r = self._client.get(f"{self._base}/api/public/health")
            return r.status_code < 500
        except httpx.HTTPError:
            return False

    # ---- tRPC 过程 ------------------------------------------------------
    def create_project(self, name: str) -> str:
        """建项目(名称 f"{项目id} · {项目名}",锚定靠我方库里的 id)。"""
        d = self._trpc("projects.create", {"name": name, "orgId": self._org_id})
        return d["id"]

    def create_api_key(self, project_id: str) -> tuple[str, str]:
        """签发项目级密钥对(明文 sk 仅此一次返回,调用方负责入库)。"""
        d = self._trpc("projectApiKeys.create", {"projectId": project_id})
        # displaySecretKey 是掩码(sk-lf-...xxxx);secretKey 才是仅此一次的明文
        return d["publicKey"], d["secretKey"]

    def rename_project(self, project_id: str, name: str) -> None:
        self._trpc("projects.update", {"projectId": project_id, "name": name})

    def delete_project(self, project_id: str) -> bool:
        """删 Langfuse 项目;已删/无权(Langfuse 同报 not a member)容忍为已删。"""
        try:
            self._trpc("projects.delete", {"projectId": project_id})
            return True
        except RuntimeError as e:
            if "not a member" in str(e):
                return False
            raise

    # ---- 内部 -----------------------------------------------------------
    def _login(self) -> None:
        csrf = self._client.get(f"{self._base}/api/auth/csrf").json()
        r = self._client.post(
            f"{self._base}/api/auth/callback/credentials",
            data={"email": self._email, "password": self._password,
                  "csrfToken": csrf.get("csrfToken", ""), "json": "true"})
        if r.status_code != 200:
            raise RuntimeError(f"Langfuse 管理账号登录失败(HTTP {r.status_code})")
        self._logged = True

    def _trpc(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        """tRPC 单调用:401 自动重登一次;错误上抛带服务端 message。"""
        for attempt in (1, 2):
            if not self._logged:
                self._login()
            r = self._client.post(
                f"{self._base}/api/trpc/{path}",
                json={"json": payload})
            if r.status_code == 401 and attempt == 1:
                self._logged = False
                continue
            try:
                body = r.json()
            except ValueError:
                body = {}
            if r.status_code >= 400:
                msg = (body.get("error", {}).get("json", {})
                       .get("message", f"HTTP {r.status_code}"))
                raise RuntimeError(f"Langfuse {path} 失败:{msg}") from None
            return body.get("result", {}).get("data", {}).get("json", {})
        raise RuntimeError("Langfuse tRPC 重登后仍失败(不可达)")
