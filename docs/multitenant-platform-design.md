# 多租户平台基座：调研与演进方案

**日期**：2026-12-10
**目标**：给单管理员自托管平台引入多租户——租户管理界面、权益(plan)/资源/配额分配；基座形态业界常见、方便企业接入（飞书/钉钉/企微登录）。
**性质**：平台能力演进方案。本文档 = 业界调研结论 + 我们的分阶段落地设计，代码未动。

---

## 1. 现状盘点（我们今天是什么）

### 1.1 账号与鉴权

- **无 user 表**。唯一的「人」是 `contact`（微信 sender wxid + display_name）
- 登录 = `/api/login`（单管理员 username/password，settings 里）→ 前端持 admin key → 全 API 走 `X-Admin-Key`（`require_admin` 单一原语，回环兜底，常数时间比较）
- `/api/login/start` + 二维码 = 管理员绑微信（iLink 单 bot 通道）
- **项目归属 = `project.sender`（wxid）**——「谁的」链路止于微信身份

### 1.2 资源与计量

| 维度 | 现状 | 多租户要变成 |
|---|---|---|
| 模型 | `model_config` 全局池，人人可用全部 | 平台资源，按租户/plan 授权子集 |
| 技能包 | `skill_pack`/`project_pack` 项目级授权 | 并入权益模型 |
| 用量 | turn_event + 转录索引（/api/usage 已按项目聚合） | 挂租户维度做配额判定 |
| 执行面 | 宿主机本地进程（executor='local'） | 按既有 10-20 路线（物理隔离另行演进） |
| 通道 | 微信 iLink 单 bot（sender 区分人）+ web 管理台 | web 登录做多租户主通道；微信 sender 映射 user |

### 1.3 与既有拍板的关系（不冲突）

10-20 容器租户隔离路线管**执行面物理隔离**（P0 逻辑 → P1 每租户 rootless → P2 K8s）；本方案做 **P0「逻辑隔离」的平台基座**（账号/组织/权益/配额/管理界面）。两者互补：逻辑基座先行，执行面物理隔离按既有三阶段推进。

---

## 2. 业界调研结论一：认证与账号模型

> 一手来源：OAuth 2.1 draft-17、Auth0/GitHub/Google Workspace/Vercel 官方文档、企微/飞书/钉钉开放平台文档。全文见 `research/auth-model.md`。

### 2.1 OAuth 的正确姿势：我们先当 Client，不当 Provider

- 接飞书/钉钉/企微/GitHub 登录 = 平台是 **OAuth Client**（授权码 + PKCE）——绝大多数 SaaS 的姿势，OAuth 2.1 也只认这条路
- 只有当第三方程序（CLI/MCP 工具/集成）要代表用户调我们的 API 时，才需要自己当**授权服务器**——那是生态成熟后的事
- 演进次序（业界惯例）：**session cookie（BFF）→ PAT（CLI/Agent 用）→ OAuth Provider（生态期）**。浏览器应用官方推荐 BFF：token 留后端，前端持 cookie 会话

### 2.2 组织账号的共同形状（GitHub/Google/Vercel 三家对齐）

**user（人）是一等实体；org 是容器；membership 是带角色的关联表；资源挂 scope；个人 scope 与 org scope 并存。**

- 个人账号永远是登录主体（GitHub 个人仓库 vs org 仓库并存）
- 角色起步 owner/member 两档够用，嵌套 team 不做
- 企业 SSO（SAML/OIDC）业界一致**后置且作为付费门槛**（GitHub Team 档、Vercel Enterprise 档）

### 2.3 企业 IM 登录（飞书/钉钉/企微）：授权码变体 + identity 两张表

三家本质同构：前端拿 code → 后端用应用凭证换 access_token → 拉用户信息。

| | 应用凭证 | 企业标识 | 身份字段 |
|---|---|---|---|
| 企微 | corpid/secret/agentid | corpid | userid、unionid |
| 飞书 | app_id/app_secret | tenant_key | open_id/union_id |
| 钉钉 | appKey/appSecret | corpId | userid/unionId |

**通用架构（我们要抄的）**：
- `users` + `identities(provider, provider_uid, user_id)` 两张表，一个 user 挂多个 identity（换 IM = 补绑合并，凭手机号/邮箱或人工确认）
- **租户级 IM 配置**：每个租户存自己的 corp_id/app_key/secret（org_im_config）——「租户自带 IdP 凭证」，同 provider 按 tenant 隔离。这正是「企业接入」的钥匙：企业 A 的管理员在自己租户里填飞书 app_id/secret，成员即可飞书扫码进本租户

### 2.4 自建 vs 接 IdP

自建（用户名密码 + 服务端 session + BFF）起步最快、无外部依赖，代价是密码/2FA/会话安全自己扛——**我们的场景（单机自托管 SQLite）起步选自建**，identity 表留好协议位，未来要 SAML/全家桶再评 Zitadel（Go 单二进制、原生多租户 org）或 Authelia（最轻）。

---

## 3. 业界调研结论二：数据隔离 / RBAC / 配额

> 一手来源：AWS Well-Architected SaaS Lens、Sentry/Vercel/Supabase/OpenAI 官方文档、SQLite 官方论坛。全文见 `research/data-rbac-quota.md`。

### 3.1 数据隔离三型

AWS 术语：**pool**（全共享，行级 tenant_id）/**silo**（每租户独占栈）/**bridge**（混合）。共识：pool 是 SaaS 默认起点；SQLite 无 RLS，官方论坛结论——**用户不能提交任意 SQL 的自托管平台，应用层过滤是首选**；要更强隔离可走「每租户一个 SQLite 文件」（bridge 型，成本极低）。

### 3.2 RBAC

owner/admin/member 是共识三档（Sentry 五角色、MVP 两档够）。**存储=数据库联表（membership 带 role 列），权威源是库**；ABAC/ReBAC 到「资源级分享+百万级资源」才值得——我们是纯 RBAC 场景。

### 3.3 配额工程模型

**四维分开建模**：并发 / 速率 / 存量（项目数、成员席位）/ 周期用量（月 token，挂账单）。
**双档控制**（OpenAI 同款）：软限（spend alert 通知不断流）+ 硬限（429 拒）。
**检查点分层**：入口中间件预检（并发/速率，便宜同步拒）→ 资源创建前（存量）→ **异步计量 + 周期核算**（token 类不在每请求同步判）。
**metering 两张表**：不可变事件表（tenant_id/metric/quantity/idempotency_key）+ (tenant, period, metric) 聚合表；plan 表 = 每 plan 一组限额数值，检查只读 plan+聚合表。**我们的 turn_event 已经是事件表**——加 tenant 维度即可复用。

### 3.4 四家共同形状

Vercel/Supabase/OpenAI/Sentry 一致：**组织（计费与权益单位）→ 项目（资源与工作区单位）两层；plan 挂组织，项目是配额与权限的作用域；角色「组织级粗 + 资源级细」**。

### 3.5 租户上下文传递

path 前缀 `/orgs/{id}`（Supabase/GitHub 风格，自托管单域名最常见、改造最小）> header（OpenAI 型）> subdomain（需泛域名，不适用）。**权威租户身份从认证凭据反查，路由参数只做匹配校验**（防越权）。

---

## 4. 我们的演进设计

### 4.1 总形状（对齐业界共识）

```
平台管理员(superadmin)                       ← 现有 admin 升级,看全局
└── 租户 tenant/org(计费与权益单位)           ← 新增,plan 挂这里
    ├── membership(role: owner/admin/member)   ← 角色三档
    ├── 身份接入 identities(provider/uid)      ← 微信/企微/飞书/钉钉/local 平级,全部可选
    │   └── tenant_im_config(租户自带 IM 凭证,企业接入的钥匙)
    └── 项目 project(tenant_id + owner_user_id) ← 归属主键换血:不再以 sender 定归属
        └── 会话/轮次/用量(现有,计量事件源)

通道层(与账号解耦,全部可选):
  微信 iLink bot / 企微·飞书·钉钉扫码或 bot / web 登录
  └─ 通道身份(sender/open_id/userid)→ identities 映射到人;
     回信地址(channel_contact)是通道子域的投递配置,不是账号属性
```

**个人 scope 与 org scope 并存**（GitHub/Vercel 同款）：每个 user 出生自带一个「个人租户」，现有数据（管理员微信+2 项目）迁入个人租户，行为零变化。

**关键修正（用户拍板）**：微信 sender **不是必填、不配拥有特殊位**——它只是 IM 通道子域的一个身份。纯 web 用户（账号密码/飞书登录）不绑微信完整可用；一个项目可以没有任何微信投递地址。

### 4.2 数据模型（pool 型 + 应用层收口）

```sql
-- 身份层(认证):人是一等实体,一个 user 挂多个 identity(全部可选、平级)
user(id, username, password_hash, display_name, is_superadmin, created_at)
user_identity(id, user_id, provider, provider_uid,        -- wechat/wework/feishu/dingtalk/local
              created_at, UNIQUE(provider, provider_uid))

-- 组织层(授权):租户与成员
tenant(id, name, slug, plan_id, owner_user_id, is_personal, created_at)
membership(id, tenant_id, user_id, role, created_at,      -- owner/admin/member
           UNIQUE(tenant_id, user_id))

-- 通道层(与账号解耦):回信地址是通道子域的投递配置,可没有
channel_contact(provider, provider_uid,                    -- 微信 sender/open_id/userid…
                display_name, updated_at,                  -- 现有 contact 表升级
                PK(provider, provider_uid))                -- 不再隐含「项目归属」

-- 企业接入:租户自带 IdP 凭证(企微/飞书/钉钉各一行)
tenant_im_config(tenant_id, provider,                     -- wework/feishu/dingtalk
                 corp_id, app_key_encrypted, app_secret_encrypted,
                 agent_id, enabled, UNIQUE(tenant_id, provider))

-- 权益:plan = 每 plan 一组限额数值(配额检查只读这里+聚合表)
plan(id, name, price_monthly,
     max_members, max_projects, max_concurrent_turns,
     monthly_token_quota, model_set, pack_set, created_at)

-- 项目归属换血:sender 降级为可选投递地址,tenant+owner 才是归属
project(+tenant_id NOT NULL, +owner_user_id, sender → nullable「微信回信地址」)

-- 计量:事件表复用 turn_event(加 tenant_id 冗余列,写入时落);
-- 聚合表新增 usage_rollup(tenant_id, period, metric, quantity, UNIQUE(tenant_id,period,metric))
-- 模型/技能包授权:现有 project_pack 扩展或 tenant_resource_grant(tenant_id, kind, ref_id)
```

**SQLite 无 RLS 的收口**：不引入视图/触发器兜底（我们是自托管、用户不能提交任意 SQL）——**收口在仓储层**：所有按租户隔离的查询走统一的 tenant 上下文参数（FastAPI 依赖注入 `current_tenant`），架构测试保证「涉租户表查询必带 tenant_id」（静态扫描 SQL 或仓储基类强制）。大客户强隔离需求出现时走「每租户一库文件」（10-20 路线的 P1 天然衔接）。

### 4.3 认证与会话（BFF,自建起步；微信是可选通道不是必经）

- **web 登录**：username/password（bcrypt）→ 服务端 session（HttpOnly cookie，内存/SQLite session 表）→ 全 API 鉴权从 `X-Admin-Key` 渐进迁移到 session（admin key 保留为 PAT 雏形）。**不绑任何 IM 也完整可用**
- **IM 通道（可选接入，彼此平级）**：微信 iLink bot / 企微·飞书·钉钉 bot 或扫码。通道身份（sender/open_id/userid）→ identities 反查 user → 活跃租户；绑定/解绑是 user 的可选配置项
- **企业 IM 登录（P2,钥匙已备）**：租户管理员在 tenant_im_config 填本企业飞书 app_id/secret → 成员扫码（授权码+PKCE 变体）→ identities(feishu, union_id) 补绑或建 user
- **什么时候自己当 OAuth Provider**：生态期（CLI/MCP 工具代表用户调 API）——届时 PAT 先行，授权码+设备流殿后

### 4.4 权益与配额（检查点分层）

| 维度 | 检查点 | 档位 |
|---|---|---|
| 并发轮 | 消息入口（微信/网页发消息前） | 硬限：拒新轮+提示 |
| 存量（项目/成员） | 创建/邀请前 | 硬限 |
| 速率 | 入口中间件（每租户简单计数窗） | 软限优先（警告） |
| 月 token | **异步计量**：turn_event 聚合进 usage_rollup，新轮入口读聚合表 | 软限(80% 告警)+硬限(100% 停新轮,可配) |

平台管理员可对单个租户**手工覆盖 plan 限额**（tenant_quota_override）——私有化交付常见诉求。

### 4.5 API 形态

新管理/租户域 API 走 path 前缀：`/api/orgs/{slug}/...`；现有项目域 API 不动 URL，**租户从 session 反查**（`current_tenant` 依赖）注入,路由参数只做匹配校验。`X-Admin-Key` 兼容期保留（映射到 superadmin）。

### 4.6 租户管理界面（本轮交付原型）

可交互原型：同目录 `multitenant-admin-prototype.html`（分享链接见交付消息，有效期 7 天）。

平台管理员视角（超管台）：
- **租户列表**：名称/plan/成员数/项目数/本月 token 水位条/状态(启用停用)
- **租户详情**：成员管理（邀请/角色/移除）、权益（plan 切换+限额覆盖）、资源（模型子集/技能包授权）、配额水位（并发/月 token 图表）、企业接入（企微/飞书/钉钉凭证配置+连接测试）、用量明细（rollup 下钻）

### 4.7 分阶段落地

| 阶段 | 内容 | 依赖 |
|---|---|---|
| **P0 基座**（本方案批准后即动） | user/identity/tenant/membership/plan 表 + 迁移（现有数据→个人租户）+ session 登录 + **租户管理界面**（成员/plan/限额字段可编辑） | 无 |
| **P1 执法** | 配额检查点四维落地 + turn_event 加 tenant_id + usage_rollup 聚合任务 + 模型/技能包按租户授权 | P0 |
| **P2 企业接入** | 企微/飞书/钉钉扫码登录（tenant_im_config + 授权码回调）+ PAT | P0 |
| **P3 生态**（远期） | OAuth Provider（授权码+设备流）、SAML、租户级执行面物理隔离（接 10-20 路线 P1 rootless） | P2 |

### 4.8 决策点（需要你拍板，≤3）

1. **数据隔离**：pool+tenant_id+仓储层收口（推荐,业界默认）vs 每租户一库文件（bridge,强隔离但查询/迁移翻倍）
2. **登录起步**：自建 username/password+session（推荐,零外部依赖）vs 先接 Zitadel/Authelia（全家桶但多一个关键运维组件）
3. **P0 界面切口**：只做平台管理员视角的租户管理台（推荐,先把权益/配额管起来）vs 连租户端成员视角一起出（工作量大半）
