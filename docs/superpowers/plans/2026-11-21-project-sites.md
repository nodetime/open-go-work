# 项目级站点能力(ADR-013)实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 每个项目可把工作区动态服务发布为临时站点:项目级 `sites/site.db` 自治声明 + 平台 `port_registry` 全局仲裁 + systemd user 托管 + 探活告警 + IM/Web/MCP 三层控制。

**Architecture:** 双层元数据(项目自治 + 平台仲裁),运行器抽象(systemd user 实现,二期可换 compose),控制面三层同语义。两个代理并行:A(后端核心)与 B(控制面),文件集不相交(见所有权表),共享契约以本计划 §0 为准。

**Tech Stack:** FastAPI + SQLAlchemy 2.0 + systemd user unit + pytest(后端);React+TS+Tailwind+shadcn(前端);FastMCP(MCP server)

**Spec:** `open-go-work/docs/adr/2026-11-21-project-sites-publishing.md`(ADR-013,先读它)

## Global Constraints

- 端口段 **4700–4799**;平台 8300 / 网关 4600 / orca 6768 不得占用
- 每项目站点配额 **≤3**;探活间隔 60s;连续失败阈值 3 次
- 分层红线:`api → application → domain` 单向,上层不 import infrastructure(AST 契约测试会红)
- 门禁:`ruff check src tests` / `mypy src` / `pytest` / `npm run build` 全绿;ruff/mypy 锁版(ruff==0.16.7, mypy==2.3.1)
- 单测强制:每个任务 TDD(先红后绿),禁止无测试提交
- 提交信息中文,结尾 `Co-Authored-By: Claude Code <noreply@anthropic.com>`

## §0 共享契约(两代理都必须遵守,不得改动签名)

```python
# domain/site.py(A 实现,B 消费)
@dataclass(frozen=True, slots=True)
class Site:
    id: int
    project_id: int
    name: str
    dir: str                    # 相对项目根
    cmd: str
    port: int | None            # 分配后落值
    status: str                 # registered/running/paused/failed/dead
    created_at: str; updated_at: str
    last_probe_at: str; probe_ok: bool | None

SITE_PORT_MIN, SITE_PORT_MAX = 4700, 4799
SITE_QUOTA_PER_PROJECT = 3
PROBE_FAIL_LIMIT = 3

class SiteError(Exception): ...            # 基类
class SiteQuotaExceeded(SiteError): ...    # 配额满
class SitePortConflict(SiteError): ...     # 属性 occupied_by: str(占用者描述)
class SiteNotFound(SiteError): ...
class SiteStartError(SiteError): ...       # 启动执行失败

# application/site_service.py(A 实现,B 消费;构造参数见 Task A3)
class SiteService:
    def publish(self, project_id: int, name: str, dir: str, cmd: str,
                port: int | None = None) -> Site           # 配额→仲裁→启动→running;失败抛 SiteError 族
    def pause(self, project_id: int, name: str) -> Site    # 停 unit;端口保留登记
    def resume(self, project_id: int, name: str) -> Site   # 同端口重启→探活
    def delete(self, project_id: int, name: str) -> None   # 停+回收+删声明
    def list(self, project_id: int) -> list[Site]
    def probe_all(self) -> list[tuple[int, str, bool]]     # (project_id, name, ok);3 连败置 dead
    def start_probe_timer(self) -> None                    # 60s asyncio 循环(幂等)
```

**文件所有权(不相交,违者合并冲突自负):**

| 代理 | 独占文件 |
|---|---|
| **A** | `src/domain/site.py`、`src/application/site_service.py`、`src/application/ports.py`(只增不改)、`src/infrastructure/site_store.py`、`src/infrastructure/site_runner.py`、`src/infrastructure/repositories.py`(只增 PortRegistryRow + create_all)、`src/api/routes.py`(只增站点段)、`src/api/schemas.py`(只增)、`src/main.py` 的 `SiteService` 构造与 `app.state.site_service`、`src/migrations/versions/e014_port_registry.py`、tests:`test_site_store.py`/`test_site_runner.py`/`test_site_service.py`/`test_api_sites.py` |
| **B** | `src/domain/message_router.py`(词表加 site)、`src/application/process_message.py`(/站点 指令族 + 可选 `site_service` 参数)、`src/infrastructure/mcp_server.py`(新)、`src/migrations/` 不动、`apps/web/src/**`(站点卡片 + 全局登记页)、tests:`test_message_router.py`/`test_process_message.py`(site 用例)/`test_mcp_server.py` |
| **主会话(我)** | `src/main.py` 的 MCP 挂载与探活定时器启动、`process_message` 注入真实 `site_service`、合并与验收 |

**B 对接 A 的方式:** B 的测试全部用 fake SiteService(实现 §0 签名);B 不 import A 的真实实现。运行时接线由主会话在合并阶段完成。

---

### Task A1: domain/site.py + SiteError 族

**Files:** Create `src/domain/site.py`;Test `tests/unit/test_site_domain.py`
**Produces:** §0 的 Site/SiteError 全部符号

- [ ] 失败测试:构造 Site、断言常量值(4700/4799/3)、SitePortConflict 带 occupied_by
- [ ] 跑红 → 实现 → 跑绿 → `git commit -m "feat(sites): domain 站点值对象与错误族"`

### Task A2: SiteStore(项目级 site.db)+ PortRegistryRow(平台 db)

**Files:** Create `src/infrastructure/site_store.py`(SqliteSiteStore:per-project engine,`for_project(cwd)`,表sites create_all,方法 upsert/get/list_of/set_status/set_probe/delete);Modify `src/infrastructure/repositories.py`(PortRegistryRow:port PK/project_id/site_name/bind_ip/status/registered_at/last_probe_at/probe_ok,Base.metadata.create_all 自动建);`src/application/ports.py` 增 `SiteStore`/`PortRegistry`/`SiteRunner` Protocol(只增)
**Test:** `tests/unit/test_site_store.py`(内存库:upsert 往返、list_of 按 project 过滤、set_probe;port_registry:register 冲突返回 False、release 后可再登记)

- [ ] 红→绿→commit `feat(sites): 双层存储(项目 site.db + 平台端口登记)`

### Task A3: SiteRunner(systemd user)+ SiteService 编排

**Files:** Create `src/infrastructure/site_runner.py`(SystemdSiteRunner:unit 名 `open-go-work-site-p{pid}-{name}.service`,生成 unit 到 `~/.config/systemd/user/`,daemon-reload,start/stop/is_active 经 `systemctl --user`(**带 XDG_RUNTIME_DIR 回填**,抄 `_common._subprocess_env` 模式),`StandardOutput=append:{dir}/logs/{name}.log`,`Restart=on-failure`;构造参数 `serve_ip: str = "0.0.0.0"` 备用);Create `src/application/site_service.py`(SiteService,构造:`projects: ProjectStore, site_stores: SiteStoreFactory, registry: PortRegistry, runner: SiteRunner, alerter=None`;publish 流程:配额→仲裁两查→runner.start→探活一次→双写;probe_all 3 连败置 dead + alerter);Modify `src/main.py`:构造与 `app.state.site_service`(探活定时器启动留给主会话合并阶段)
**Test:** `tests/unit/test_site_service.py`(FakeRunner/FakeRegistry/临时项目;全流程:发布→running、配额第4个抛 SiteQuotaExceeded、端口冲突抛 SitePortConflict 且 occupied_by 指向占用者、暂停/恢复同端口、probe 3 连败→dead+alerter 收到告警)、`tests/unit/test_site_runner.py`(unit 文件内容含 Restart=on-failure 与 append 日志行;monkeypatch subprocess 断言 systemctl 调用)

- [ ] 红→绿(全流程逐条)→ commit `feat(sites): 运行器与发布编排(配额/仲裁/探活)`

### Task A4: API 端点

**Files:** Modify `src/api/routes.py`(站点段:`GET/POST /api/projects/{pid}/sites`、`POST /api/projects/{pid}/sites/{name}/pause|resume|probe`、`DELETE /api/projects/{pid}/sites/{name}`、`GET /api/port-registry`、`DELETE /api/port-registry/{port}`);Modify `src/api/schemas.py`(SiteItem/PortRegistryItem/SiteCreateIn);错误映射:SiteError 族→422/409(SitePortConflict→409 带 occupied_by)
**Test:** `tests/unit/test_api_sites.py`(env 模式仿 test_api_sessions:发布→列表→暂停→恢复→删除→登记页;配额 409;端口冲突 409)
- [ ] 红→绿→commit `feat(sites): 站点 API 与全局端口登记端点`

---

### Task B1: IM `/站点` 指令族

**Files:** Modify `src/domain/message_router.py`(`"站点": "site"` 入 `_KNOWN_SLASH`,site 词法:`/站点` 列表、`/站点 发布 名 目录 命令...`、`/站点 暂停|恢复|删除 名`、`/站点 2`=发布表单回数字交互可简化为直达参数式);Modify `src/application/process_message.py`(构造参数 `site_service=None`;`_handle_command` 增 `site` 分支:发布/列表/暂停/恢复/删除,回执带 URL;`site_service` 缺失时回「站点能力未装配」)
**Test:** `tests/unit/test_process_message.py` 增 `FakeSiteService`(实现 §0 签名,记录调用)与用例:发布回执含 URL、列表、暂停/恢复、无服务时引导文案
- [ ] 红→绿→commit `feat(sites): IM /站点 指令族(发布/列表/暂停/恢复/删除)`

### Task B2: 平台 MCP server(站点工具)

**Files:** Create `src/infrastructure/mcp_server.py`(FastMCP 实例工厂 `create_site_mcp(site_service)`,工具 `site_publish/site_pause/site_resume/site_delete/site_list/site_probe`,全部带 `project_id: int`;返回结构化文本);`pyproject.toml` 加 `mcp` 依赖(`uv add mcp`);挂载说明写入模块 docstring(主会话合并时在 main.py `app.mount("/mcp", mcp_app.streamable_http_app())`,X-Admin-Key 鉴权与平台一致)
**Test:** `tests/unit/test_mcp_server.py`(fake SiteService 注入,直调工具函数断言参数透传与返回文本;一个 mini FastAPI 挂载冒烟)
- [ ] `uv add mcp` → 红→绿→commit `feat(sites): 平台 MCP server 站点工具(带 project_id)`

### Task B3: Web 前端(项目站点卡片 + 全局端口登记页)

**Files:** Create `apps/web/src/components/SitesCard.tsx`(项目视图卡片:列表/状态灯/发布表单/暂停恢复删除钮,API 对接 Task A4 契约);Create `apps/web/src/lib/sitesApi.ts`(fetch 封装);全局端口登记页:`apps/web/src/pages/overview/` 或独立页(路由挂法从现有 pages 惯例),表格列:项目/ip/端口/站点/登记时间/状态/探活 + 释放钮
**Test:** `npm run build`(tsc 严格)必须过;`npm test` 不回归
- [ ] 组件→对接→build 绿→commit `feat(sites): Web 站点卡片与全局端口登记页`

---

### Task M1(主会话):合并接线与验收

- [ ] 合并检查两代理产出;`src/main.py` 接线:`SqlitePortRegistry(engine)`、`SystemdSiteRunner`、`SqliteSiteStore.for_project` 工厂、`SiteService(...)`、`app.state.site_service`、`process_message(site_service=...)`、`site_service.start_probe_timer()`、MCP `app.mount("/mcp", ...)`
- [ ] 四门禁全绿 + ADR-013 §4 五条验收场景逐条手验
- [ ] 汇报
