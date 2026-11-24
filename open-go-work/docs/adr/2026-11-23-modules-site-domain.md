# ADR:域容器定名 modules/ 与 site 域抽取(第二域)

日期:2026-11-23 · 状态:已实施 · 前置:ADR-013(站点)、2026-11-22 MCP 域收敛

## 背景

MCP 域打样(2026-11-22)后做了三方评审(GitHub 先例调研 + 后端域评审 + 前端 feature 评审,
结论:结构成立但护栏欠账)。本 ADR 记录随之落地的四件事。

## 决策

### D1:域容器 `domains/` 改名 `modules/`

调研(11 个参照仓)证实:顶层 `domain/`(共享业务层)+ `domains/*/domain/`(域内层)的
「一词双义」全业界零先例;Python/TS DDD 圈域容器主流名是 `modules/`
(Sairyss/domain-driven-hexagon、BrunoTanabe/fastapi-clean-architecture-ddd-template
均为此名,后者与我们的「域内嵌四层」完全同构)。改容器名(1 个域)比改顶层(18 模块
全仓引用)便宜十倍,视觉冲突直接消解。混合态(技术分层 + 域容器)本身有 PostHog/
Sentry 多年稳态背书,不追求全仓域化。

### D2:site 域抽取(第二域,按打样模板复制)

```
modules/site/
├── domain/site.py(域对象+错误族)+ ports.py(SiteStore/PortRegistry/SiteRunner 三协议)
├── application/site_service.py(发布编排:配额→仲裁两查→启动→探活→双写)
├── infrastructure/{site_runner,site_store,port_registry}.py
└── api/routes.py(站点六路由 + 端口登记两路由,自 routes.py 迁出 ~120 行)
```

前端对称:`features/site/`(api.ts + meta.ts + SitesCard)。
MCP 域的 `SiteOps` 端口留在 mcp 域(消费方持有,结构化类型匹配 site 域实现)。

### D3:P0 护栏(评审一致的先决条件)

1. **架构红线盖住 `modules/*`**(test_architecture.py +3 规则):域内四层同向
   (api/infrastructure 同为外侧)、域外只走门面禁深穿(顶层 infra 例外:许域
   infra/domain、禁域 application/api;shim 豁免)、域内 domain 纯 Python 零框架。
2. **admin-key 收拢**:`api/auth.py` 单一出处(require_admin + admin_gate ASGI 工厂),
   替换三处人肉同步副本(主路由/域路由/挂载门)。
3. **Base 解环**:ORM DeclarativeBase 抽 `infrastructure/db_base.py` 单源——
   site 域 port_registry 反向取 Base 时与 repositories import 区互拉成环;
   alembic env.py 同源切换,metadata 语义不变。
4. **存量 bug**:前端 signOut 清错 key 名(admin_key→open-go-work_key),退出登录
   从未真正清凭据。

### D4:mcp 域整备(评审 P1)

- wiring 自 application 移入 domain(纯策略常量非用例,消掉 claude_runner
  infra→域 application 的反向边)
- pilot 契约常量化(domain/constants.py:server/tool/引用全名,原三处字面量分居)
- 删投机 API:McpProber 端口(声明后无人走)、HealthStatus.is_healthy、
  McpConnector.credential_ref(均无消费者,YAGNI)
- 前端:fetchMcpInfo 401 抛 NeedKeyError(全仓标准重登路径)+ 卡片错误态;
  McpCard 分流入口(变体选择收回家族内部,对齐 pages 的 index 分流语法)

## 后果

- 旧路径兼容 shim ×6(site 四件 + domain/site.py + mcp 两件),下个版本按
  checklist 删(approve_bridge shim 删除前须确认无存活 CC 池指向旧路径)
- 下一个域化候选待真实痛点驱动;approval 域缓行(传输/业务边界未画)
- 725 单测全绿(含 6 条架构红线),行为零变化

## 过程实案(给下一次域迁移的避坑清单)

1. 域包名禁与 PyPI 包撞名(mcp 域首版顶层 `mcp/` 遮蔽 FastMCP SDK,当场炸)
2. 包 `__init__` 门面会连带初始化:任何「顶层 → 域子模块」import 都触发门面,
   门面又拉 application → 顶层 ports,即成环;解法是共享物(Base)抽独立无依赖模块
3. shim 的 `import *` 不透传下划线私有名,测试 monkeypatch 必须打域内真身
4. 抽路由段时 schemas 的 import 清单要逐符号核对(漏一个 body 模型,参数
   静默变 query,接口 422)
