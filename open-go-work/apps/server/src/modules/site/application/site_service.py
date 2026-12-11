"""站点发布编排(ADR-013 §3.2):配额 → 端口仲裁两查 → 启动 → 探活 → 双写。

SiteService 只认识端口(Protocol)与领域对象;systemd 与两级 SQLite 都是
注入的实现。签名即 §0 共享契约(B 代理按此消费),不许改动。
"""
from __future__ import annotations

import asyncio
import builtins
import contextlib
import logging
import time
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

from application.ports import ProjectStore
from domain.project import Project
from modules.site.domain.ports import PortRegistry, SiteRunner, SiteStore
from modules.site.domain.site import (
    PROBE_FAIL_LIMIT,
    SITE_PORT_MAX,
    SITE_PORT_MIN,
    SITE_PROBE_INTERVAL_SEC,
    SITE_QUOTA_PER_PROJECT,
    PortEntry,
    Site,
    SiteError,
    SiteNotFound,
    SitePortConflict,
    SiteQuotaExceeded,
    SiteStartError,
    validate_site_name,
)

logger = logging.getLogger(__name__)

# 启动首次探活的轮询窗口:systemctl start 返回(Type=simple)只保证 fork 成功,
# 进程到端口可服务还有初始化窗口;单次即探必竞态(2026-11-22 demo 实案:
# journal Started/Stopped 同秒——node 还没监听就被判死回滚)。窗口内任一次通
# 即过,超时仍不通才判死回滚。
_START_PROBE_WINDOW_SEC = 10.0
_START_PROBE_INTERVAL_SEC = 0.4


class SiteAlerter(Protocol):
    """崩溃告警出口(微信机主),与 ScheduleAlerter 同形状。"""

    async def alert(self, text: str) -> None: ...


SiteStoreFactory = Callable[[str], SiteStore]
"""项目 cwd → 该项目的 site.db store(per-project engine,工厂由组装根给)。"""


class SiteService:
    def __init__(
        self,
        projects: ProjectStore,
        site_stores: SiteStoreFactory,
        registry: PortRegistry,
        runner: SiteRunner,
        alerter: SiteAlerter | None = None,
    ) -> None:
        self._projects = projects
        self._site_stores = site_stores
        self._registry = registry
        self._runner = runner
        self._alerter = alerter
        self._probe_task: asyncio.Task | None = None
        self._bg: list[asyncio.Task] = []  # 告警任务强引用防 GC(schedule 同款)
        # 连败计数(进程内存):重启清零, dead 判定最多多等 3 个周期——
        # 可接受(误杀代价 > 晚 3 分钟);终态落两级表,重启不丢 dead 事实
        self._fail_streak: dict[tuple[int, str], int] = {}

    # ---- 控制面(§0 契约) ----
    def publish(
        self, project_id: int, name: str, dir: str, cmd: str,
        port: int | None = None,
    ) -> Site:
        """配额 → 仲裁两查 → systemd 启动 → 首次探活 → 双写登记;任一步失败
        抛 SiteError 族(API 映射 422/409/404),声明按阶段保留/置 failed。"""
        project = self._project(project_id)
        ok, err = validate_site_name(name)
        if not ok:
            raise SiteError(err)
        root = Path(project.cwd).resolve()
        target = (root / dir).resolve()
        if not target.is_relative_to(root):
            raise SiteError(f"服务目录 {dir} 越出项目根(相对路径,不许穿越)")
        store = self._site_stores(project.cwd)
        existing = store.get(project_id, name)
        if existing is not None and existing.status == "running":
            raise SiteError(f"站点 {name} 已在运行,暂停后再改发布")
        # CC 自治路径:声明可能早已直写 site.db(带 port),发布不重报端口即沿用
        effective = port if port is not None else (existing.port if existing else None)
        if effective is not None and not SITE_PORT_MIN <= effective <= SITE_PORT_MAX:
            raise SiteError(f"端口 {effective} 不在 {SITE_PORT_MIN}-{SITE_PORT_MAX} 段")
        living = [s for s in store.list_of(project_id) if s.name != name]
        if len(living) >= SITE_QUOTA_PER_PROJECT:
            raise SiteQuotaExceeded(
                f"项目站点配额已满({SITE_QUOTA_PER_PROJECT} 个),先删除再发布")
        if effective is None:
            effective = self._allocate_port()
        self._arbitrate(effective, project_id, name)

        site = store.upsert(Site(
            id=0, project_id=project_id, name=name, dir=dir, cmd=cmd,
            port=effective, status="registered",
            created_at="", updated_at="", last_probe_at="", probe_ok=None,
        ))
        self._start_and_probe(project, store, site)
        if not self._registry.register(effective, project_id, name):
            # 极小并发窗:登记被抢。回滚启动,如实报冲突(与 _arbitrate 同语义)
            with contextlib.suppress(Exception):
                self._runner.stop(site, cwd=project.cwd)
            store.set_status(project_id, name, "failed")
            raise SitePortConflict(f"端口 {effective} 启动期间被他人登记")
        if existing is not None and existing.port not in (None, effective):
            self._registry.release(existing.port)  # 换港:旧登记释放(留档)
        store.set_status(project_id, name, "running")
        self._registry.set_probe(effective, ok=True)
        self._fail_streak.pop((project_id, name), None)  # 重入清零连败计数
        fresh = store.set_probe(project_id, name, ok=True)
        if fresh is None:  # 上一行刚写过同一行,理论不可达;防御不静默
            raise SiteError("站点声明意外丢失")
        return fresh

    def pause(self, project_id: int, name: str) -> Site:
        """停 unit 保声明;端口保留登记(防抢占),状态 paused。"""
        project = self._project(project_id)
        store = self._store_of(project)
        site = self._site_of(store, project_id, name)
        self._runner.stop(site, cwd=project.cwd)  # 幂等,registered 态也安全
        self._registry_mark(site, "paused")
        updated = store.set_status(project_id, name, "paused")
        assert updated is not None  # _site_of 已确认行在
        return updated

    def resume(self, project_id: int, name: str) -> Site:
        """同端口重启 → 探活 → running(dead/failed/paused 皆可恢复重入)。"""
        project = self._project(project_id)
        store = self._store_of(project)
        site = self._site_of(store, project_id, name)
        if site.port is None:
            raise SiteError(f"站点 {name} 尚无端口(从未成功发布),请重新发布")
        self._arbitrate(site.port, project_id, name)  # 自己的旧登记放行,他人抢占拦截
        self._start_and_probe(project, store, site)
        entry = self._registry.lookup(site.port)
        ours = entry is not None and (entry.project_id, entry.site_name) == (project_id, name)
        if entry is None or entry.status == "released":
            if not self._registry.register(site.port, project_id, name):
                raise SitePortConflict(f"端口 {site.port} 启动期间被他人登记")
        elif ours:
            self._registry.set_status(site.port, "running")
        store.set_status(project_id, name, "running")
        self._registry.set_probe(site.port, ok=True)
        self._fail_streak.pop((project_id, name), None)
        fresh = store.set_probe(project_id, name, ok=True)
        assert fresh is not None
        return fresh

    def delete(self, project_id: int, name: str) -> None:
        """停进程 + 撤登记(物理删行,全局站点页同步消失)+ 删声明(全链清)。"""
        project = self._project(project_id)
        store = self._store_of(project)
        site = self._site_of(store, project_id, name)
        with contextlib.suppress(Exception):
            self._runner.stop(site, cwd=project.cwd)
        if site.port is not None:
            self._registry.remove(site.port)
        store.delete(project_id, name)
        self._fail_streak.pop((project_id, name), None)

    def list(self, project_id: int) -> builtins.list[Site]:
        project = self._project(project_id)
        return self._store_of(project).list_of(project_id)

    def probe_all(self) -> builtins.list[tuple[int, str, bool]]:
        """60s 全量探活(定时器驱动):只探 running;结果双写两级表;
        连续 PROBE_FAIL_LIMIT 败 → 置 dead(两级表)+ 机主告警(一次)。

        远端项目(node_id 非空)跳过:cwd 是节点路径,本机既无站点库也
        无法探活(2026-12-11 实报:探活轮在本机 mkdir /root/workspace/... 炸
        PermissionError)。
        """
        out: list[tuple[int, str, bool]] = []
        for project in self._projects.list_all():
            if project.node_id is not None:
                continue  # 远端项目无本地站点
            store = self._site_stores(project.cwd)
            for site in store.list_of(project.id):
                if site.status != "running" or site.port is None:
                    continue  # paused/dead/未发布不进探活轮(dead 恢复走 resume)
                ok = self._probe_safe(site, project.cwd)
                out.append((project.id, site.name, ok))
                store.set_probe(project.id, site.name, ok=ok)
                self._registry.set_probe(site.port, ok=ok)
                key = (project.id, site.name)
                if ok:
                    self._fail_streak[key] = 0
                    continue
                streak = self._fail_streak.get(key, 0) + 1
                self._fail_streak[key] = streak
                if streak >= PROBE_FAIL_LIMIT:
                    store.set_status(project.id, site.name, "dead")
                    self._registry.set_status(site.port, "dead")
                    self._fail_streak.pop(key, None)
                    self._alert_sync(
                        f"🚨 站点 {site.name} 挂了(项目 {project.name},"
                        f"连续 {PROBE_FAIL_LIMIT} 次探活失败;/站点 恢复 可拉起)")
        return out

    def probe_one(self, project_id: int, name: str) -> tuple[bool, Site]:
        """手动单点探活(网页/IM「立即探测」):只记结果,判死只归定时器。"""
        project = self._project(project_id)
        store = self._store_of(project)
        site = self._site_of(store, project_id, name)
        ok = self._probe_safe(site, project.cwd)
        if site.port is not None:
            self._registry.set_probe(site.port, ok=ok)
        updated = store.set_probe(project_id, name, ok=ok)
        assert updated is not None
        return ok, updated

    def start_probe_timer(self) -> None:
        """60s asyncio 探活循环;幂等(重复调用不叠加)。"""
        if self._probe_task is not None and not self._probe_task.done():
            return
        self._probe_task = asyncio.create_task(self._probe_loop())

    # ---- 登记页(全局端口登记) ----
    def registry_list(self) -> builtins.list[PortEntry]:
        return self._registry.list_all()

    def registry_release(self, port: int) -> bool:
        """已废弃的软释放(置 released 留档):保留给 resume 恢复路径,页面不再调用。"""
        return self._registry.release(port)

    def registry_delete(self, port: int) -> bool:
        """全局站点删除(级联):定位到占用站点就走项目级全链清
        (停进程 + 删声明 + 删登记行);孤儿行(项目已删/声明不在)直接撤行。
        2026-12-04 用户拍板:全局删项目级同步删,双向真删。"""
        entry = self._registry.lookup(port)
        if entry is None:
            return False
        for project in self._projects.list_all():
            if project.id != entry.project_id:
                continue
            if project.node_id is not None:
                break  # 远端项目无本地站点可清:落到下方直接撤登记行
            store = self._site_stores(project.cwd)
            if store.get(project.id, entry.site_name) is not None:
                self.delete(project.id, entry.site_name)
                return True
        return self._registry.remove(port)

    # ---- 内部 ----
    async def _probe_loop(self) -> None:
        while True:
            try:
                await asyncio.to_thread(self.probe_all)  # 子进程级探测离事件循环
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.warning("站点探活轮失败", exc_info=True)
            await asyncio.sleep(SITE_PROBE_INTERVAL_SEC)

    def _project(self, project_id: int) -> Project:
        # 走 Protocol 既有的 list_all 面(routes 同款线性找),不要求 store 扩接口
        project = next(
            (p for p in self._projects.list_all() if p.id == project_id), None)
        if project is None:
            raise SiteNotFound(f"项目 {project_id} 不存在")
        if project.node_id is not None:
            # 站点进程跑在控制面本机 systemd、站点库落本机 cwd:远端项目两样都没有
            raise SiteError("远端项目暂不支持站点功能(站点跑在服务器本地)")
        return project

    def _store_of(self, project: Project) -> SiteStore:
        return self._site_stores(project.cwd)

    @staticmethod
    def _site_of(store: SiteStore, project_id: int, name: str) -> Site:
        site = store.get(project_id, name)
        if site is None:
            raise SiteNotFound(f"站点 {name} 不存在")
        return site

    def _allocate_port(self) -> int:
        """平台分配:段内首个「登记空闲 + bind 可占」的端口;无空闲按冲突报。"""
        for port in range(SITE_PORT_MIN, SITE_PORT_MAX + 1):
            entry = self._registry.lookup(port)
            if entry is not None and entry.status != "released":
                continue
            if self._runner.port_bindable(port):
                return port
        raise SitePortConflict(
            f"端口段 {SITE_PORT_MIN}-{SITE_PORT_MAX} 已无空闲(配额段共 100 个)")

    def _arbitrate(self, port: int, project_id: int, name: str) -> None:
        """端口仲裁两查(ADR §3.3):①登记查重精确到占用者 → ②系统 bind 实测;
        自己的既有登记(暂停/死亡保留)放行,他人活跃占用与段外进程都拦。"""
        entry = self._registry.lookup(port)
        if (entry is not None and entry.status != "released"
                and (entry.project_id, entry.site_name) != (project_id, name)):
            raise SitePortConflict(
                f"项目 {entry.project_id} · 站点 {entry.site_name}(端口 {port})")
        if not self._runner.port_bindable(port):
            raise SitePortConflict(f"端口 {port} 被登记外进程占用(系统 bind 实测)")

    def _start_and_probe(self, project: Project, store: SiteStore, site: Site) -> None:
        """启动 + 首次探活(轮询窗口);失败回滚为 failed(杀进程、声明保留),抛 SiteStartError。"""
        try:
            self._runner.start(site, cwd=project.cwd)
        except SiteStartError:
            store.set_status(site.project_id, site.name, "failed")
            raise
        if not self._probe_until_up(site, cwd=project.cwd):
            with contextlib.suppress(Exception):
                self._runner.stop(site, cwd=project.cwd)
            store.set_status(site.project_id, site.name, "failed")
            raise SiteStartError(
                f"站点 {site.name} 进程已起但探活不通(端口 {site.port}),已回滚为 failed")

    def _probe_until_up(self, site: Site, *, cwd: str) -> bool:
        """启动探活轮询:窗口内任一次通即过(覆盖 node/dev server 初始化窗口),
        超时仍不通才判死。周期探活(probe_all)无此问题,仅启动链路需要。"""
        deadline = time.monotonic() + _START_PROBE_WINDOW_SEC
        while True:
            if self._runner.probe(site, cwd=cwd):
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(_START_PROBE_INTERVAL_SEC)

    def _registry_mark(self, site: Site, status: str) -> None:
        if site.port is not None:
            self._registry.set_status(site.port, status)

    def _probe_safe(self, site: Site, cwd: str) -> bool:
        try:
            return self._runner.probe(site, cwd=cwd)
        except Exception:
            logger.warning("站点探活异常 %s", site.name, exc_info=True)
            return False

    def _alert_sync(self, text: str) -> None:
        """探活在同步上下文(to_thread/端点线程),告警是 async:两种宿主都兜住。"""
        if self._alerter is None:
            return
        try:
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                asyncio.run(self._alerter.alert(text))
            else:
                self._bg.append(loop.create_task(self._alerter.alert(text)))
        except Exception:
            logger.warning("站点告警推送失败", exc_info=True)
