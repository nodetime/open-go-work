# 调研纪要二：数据隔离 / RBAC / 配额工程模型

> 调研员 2026-12-10 交付。来源：AWS Well-Architected SaaS Lens、Sentry/Vercel/Supabase/OpenAI 官方文档、SQLite 官方论坛、计量工程博客。

## 1. 数据隔离三型与 SQLite 等价物

AWS 官方术语：**pool**（全共享，行级 tenant_id）、**silo**（每租户独占库/栈）、**bridge**（混合，典型共享实例+每租户 schema），推荐按租户分层混用（大客户 silo、长尾 pool）。共识：pool 是 SaaS 默认起点；schema-per-tenant 隔离更强可单租户备份，代价是迁移遍历+连接管理复杂；database-per-tenant 多数场景过度设计。

**Postgres RLS 标准做法**：租户表加 tenant_id（NOT NULL+FK）→ policy 用 `current_setting('app.tenant_id')` 比对 → 会话开始 SET → `FORCE ROW LEVEL SECURITY` 连表主也受约束。

**SQLite 无 RLS**，官方论坛一手结论：若用户不能提交任意 SQL（自托管平台即是），**应用层过滤是首选**；要数据库层兜底则「视图收口 + sqlite3_set_authorizer 禁直访基表 + 触发器校验写入」，单行 TEMP 表承载当前租户上下文。另有「每租户一个 SQLite 文件」路线（天然隔离，SQLite 下成本极低）。

## 2. RBAC 标准形状

owner/admin/member/billing 基本共识。Sentry 五角色（Billing/Member/Admin/Manager/Owner）+ 团队级两级；行业建议 4-5 角色起步，**MVP 阶段 owner+member 够**。存储标准形状：**数据库联表（org_members 带 role 列）**，权限判定服务端查表；JWT claim 可作缓存但权威源是库（角色变更受 token 生命周期限制）。

引入时机：ABAC（OPA/Cedar）适合上下文条件；ReBAC（Zanzibar/OpenFGA）适合图状共享关系——**出现资源级分享/继承链且资源量百万级才值得**。「项目归属租户+少数管理员」形态纯 RBAC 即可。

## 3. 配额与计划的工程模型

**维度四类分开建模**：并发（同时运行的 agent 数）、速率（RPM/TPM）、存量（项目数/工作区/成员席位）、周期用量（月度 token/credits/消息数，挂账单）。

**OpenAI 双档控制**：spend alert（软限：通知不断流）+ hard spend limit（硬拒 429），响应头回 `x-ratelimit-remaining-*`/`Retry-After`。**Vercel 混合**：Hobby 硬帽、Pro 默认+可付费扩，防滥用类标 soft。

**检查点分层**：入口中间件做速率与并发预检（便宜、同步拒）；资源创建前做存量检查；token 用量走**异步计量+周期核算，超限后停新任务**——计费级配额不在每次请求同步精确判定。

**metering 表设计共识**：不可变**事件表**（tenant_id、resource、metric、quantity、occurred_at、idempotency_key）+ 按 (tenant, period, metric) 的**聚合表**；管道=摄入→去重→聚合→计价，聚合与计价解耦。plan 表=「每 plan 一组限额数值」，配额检查只读 plan+聚合表。

## 4. 业界四家共同形状

四家一致：**组织（计费与权益单位）→ 项目（资源与工作区单位）** 两层，配额两层分别生效。
- Vercel：team→project，数百条限额按 plan 分档，每条标 scope
- Supabase：org→project（每 project 一实例），计费从 project 级迁 **org 级**、支持 project 转移，角色分 org/project 两级
- OpenAI：org→project→API key，tier 挂 org 按累计充值自动升级，限额按模型分两级
- Sentry：org→team→project，org 五角色+team 两角色

**共性：plan/licence 挂组织，工作区（项目）是配额与权限的作用域，角色「组织级粗+资源级细」两层。**

## 5. 租户上下文的 API 传递

三种主流：path 前缀 `/orgs/{id}/...`（显式可缓存，Supabase/GitHub 风格）；subdomain（cookie 天然隔离，需泛域名，自托管单域名不适用）；header（OpenAI `OpenAI-Organization`，API-key 型场景）。共识：**权威租户身份从认证凭据反查推导，路由参数只做匹配校验**防越权。自托管单域名 → **path 前缀最常见、改造最小**。

## 来源

- AWS SaaS Lens: docs.aws.amazon.com/wellarchitected/latest/saas-lens/silo-pool-and-bridge-models.html
- Postgres RLS: aws.amazon.com/blogs/database/multi-tenant-data-isolation-with-postgresql-row-level-security、crunchydata.com、encore.dev
- SQLite 无 RLS: sqlite.org/forum（2e4b58ca… 帖）、uradical.io per-tenant SQLite 实践
- Sentry 角色: docs.sentry.io/organization/membership
- OpenAI 限额: developers.openai.com/api/docs/guides/rate-limits
- Vercel 限额: vercel.com/docs/limits
- Supabase org 计费: supabase.com/blog/organization-based-billing
- 计量管道: trychroma.com/engineering/billing、m3ter.com、flexprice.io
