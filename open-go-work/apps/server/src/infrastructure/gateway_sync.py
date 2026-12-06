"""网关模型同步器:model_config 表(事实源)→ litellm 管理 API(热生效)。

2026-12-06 表驱动设计(§docs/specs/2026-12-06-model-gateway-db-config-design.md):
external 网关形态下,模型配置唯一事实源是 SQLite model_config 表,本模块把
表投影到网关 DB(POST /model/new / /model/delete,零重启);config.yaml 种子
条目(db=False)永不动——那是兜底层。

litellm v1.111.0 实测语义(2026-12-06 逐条实弹):
- /model/new 无幂等:同名重复 new 会叠第二条 deployment → 写前必删同名
- /model/delete 只按 model_id(DB 条目是 uuid,按名字报 not found)
- /model/info 顶层 model_name + model_info.id/db_model;db=True 才是 DB 管理
  的条目(config 种子 db=False,不碰)
- api_key 网关侧加密存储,比对不了是否变更 → 对想要的别名一律先删后加,
  终态精确=表(2-5 条模型全量同步是本地毫秒级请求,开销可忽略)

失败语义(D1 b):单条失败收集进 report 不炸穿——表已落账(黄点),等下次
reconcile 自愈;网关整体不可达时同样只返回失败清单。
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import httpx

if TYPE_CHECKING:
    from domain.model_router import ModelEntry

logger = logging.getLogger(__name__)

_TIMEOUT = 5.0  # 本地容器网关,慢一步即异常


@dataclass
class SyncReport:
    """一次对账的结果(名字级别;失败不炸穿,D1 b 由下次对账自愈)。"""

    synced: list[str] = field(default_factory=list)   # 本次写入网关的别名
    removed: list[str] = field(default_factory=list)  # 本次从网关下架的别名
    failed: list[str] = field(default_factory=list)   # 失败别名(含网关不可达)

    def ok(self) -> bool:
        return not self.failed


class GatewaySync:
    """model_config 表 → 网关 DB 的投影器(external 形态专用)。

    密钥纪律:master_key/api_key 只进请求头与请求体,永不进日志。
    """

    def __init__(self, base_url: str, master_key: str) -> None:
        self._base = base_url.rstrip("/")
        self._key = master_key

    # ------------------------------------------------------------ 内部工具
    async def _call(self, method: str, path: str, body: dict | None = None) -> dict:
        """管理 API 调用:2xx 返回 json,否则抛 httpx 异常/HTTPStatusError。"""
        async with httpx.AsyncClient(timeout=_TIMEOUT) as c:
            r = await c.request(
                method, self._base + path, json=body,
                headers={"Authorization": f"Bearer {self._key}"},
            )
            r.raise_for_status()
            return r.json() if r.content else {}

    async def db_deployments(self) -> list[tuple[str, str]]:
        """网关 DB 管理的 deployment 清单 [(model_name, model_id)]。

        只取 db=True 的条目——config.yaml 种子(db=False)是兜底层,不在
        本同步器的管辖内(删不得,也不需要同步)。
        """
        d = await self._call("GET", "/model/info")
        out: list[tuple[str, str]] = []
        for m in d.get("data", []):
            info = m.get("model_info", {}) or {}
            if not info.get("db_model"):
                continue
            mid = info.get("id") or ""
            name = m.get("model_name") or ""
            if mid and name:
                out.append((name, mid))
        return out

    async def gateway_model_names(self) -> set[str] | None:
        """公开视角名单(GET /v1/models,种子+DB 合并)——synced 状态的数据源。

        网关不可达返回 None(界面灰点「未知」),不抛。
        """
        try:
            d = await self._call("GET", "/v1/models")
            return {m.get("id", "") for m in d.get("data", []) if m.get("id")}
        except (httpx.HTTPError, ValueError):
            return None

    # ------------------------------------------------------------ 对外动作
    async def reconcile(self, entries: list[ModelEntry]) -> SyncReport:
        """全量对账:网关 DB 终态 = 表的 enabled 投影。

        1) 网关有、表不想要(停用/删除) → delete 下架
        2) 表想要 → 先删同名旧 deployment(参数变更换血,防重复叠加)→ new
        """
        report = SyncReport()
        want = {e.alias: e for e in entries if e.enabled}
        try:
            deploys = await self.db_deployments()
        except (httpx.HTTPError, ValueError) as err:
            logger.warning("网关对账失败(不可达): %s", err)
            report.failed = list(want)
            return report

        by_name: dict[str, list[str]] = {}
        for name, mid in deploys:
            by_name.setdefault(name, []).append(mid)

        # 1) 下架:网关有、表不想要
        for name, mids in by_name.items():
            if name in want:
                continue
            for mid in mids:
                try:
                    await self._call("POST", "/model/delete", {"id": mid})
                    report.removed.append(name)
                except httpx.HTTPError as err:
                    logger.warning("网关下架 %s 失败: %s", name, err)
                    report.failed.append(name)

        # 2) 换血:想要的先删同名旧条目再写(终态精确=表)
        for alias, ent in want.items():
            for mid in by_name.get(alias, []):
                try:
                    await self._call("POST", "/model/delete", {"id": mid})
                except httpx.HTTPError as err:
                    logger.warning("网关换血删除 %s 失败: %s", alias, err)
                    report.failed.append(alias)
            try:
                params: dict[str, str] = {"model": ent.litellm_model}
                if ent.api_key:
                    params["api_key"] = ent.api_key
                if ent.base_url:
                    params["api_base"] = ent.base_url
                await self._call("POST", "/model/new", {
                    "model_name": alias, "litellm_params": params,
                })
                report.synced.append(alias)
            except httpx.HTTPError as err:
                logger.warning("网关写入 %s 失败: %s", alias, err)
                report.failed.append(alias)
        return report
