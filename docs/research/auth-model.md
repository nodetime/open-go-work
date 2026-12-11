# 调研纪要一：认证与账号模型（OAuth/OIDC/组织/企业 IM 登录）

> 调研员 2026-12-10 交付，来源：OAuth 2.1 draft-17、Auth0/GitHub/Google Workspace/Vercel 官方文档、企微/飞书/钉钉开放平台官方文档。

## 1. OAuth 2.0 / 2.1 现状

2.1 仍是进行中草案（draft-17，2026-10-31，拟废止 RFC 6749/6750）。相对 2.0 收紧：
- **PKCE 强制**（仅留 S256，`plain` 删除）
- **隐式流废除**、**密码 grant(ROPC)废除**
- redirect_uri 精确字符串匹配（仅 loopback 端口可变）
- 仅剩授权码/客户端凭证/refresh 三种 grant
- 公共客户端 refresh token 须发送方绑定（DPoP/mTLS）或一次性轮换
- 禁 bearer token 走 URL query；浏览器应用官方推荐 **BFF 模式**（后端持 token，cookie 会话）

**Provider vs Client**：平台接 GitHub/Google/飞书登录时是 **Client**（授权码+PKCE）——绝大多数 SaaS 的姿势。只有当第三方程序（CLI、集成、MCP 工具）要代表用户访问平台 API 时，平台才需要自己当**授权服务器**。自托管平台演进惯例：用户+session cookie（BFF，不需要 OAuth）→ CLI/Agent 用 PAT → 生态成熟才上 OAuth Provider（授权码+PKCE、设备流 RFC8628）。

## 2. OIDC 在多租户里的角色

id_token 标准 claim 只标识「人」和「受众」，**核心规范不含租户/组织 claim**，org 上下文靠自定义 claim。标杆 Auth0 Organizations：授权请求带 `organization` 参数，token 返回 `org_id`/`org_name`；API 侧须校验 org_id 可信并**按 org_id 切分数据访问**；组织角色权限进 `permissions` claim。

**企业 SSO 时机**：业界一致后置并作为付费门槛——GitHub SAML 在 Team/Enterprise 档、Vercel SAML 在 Enterprise 档。惯例路径：邮箱密码/社交登录 → 团队/组织功能 → 企业 SSO 按需最后做。

## 3. 组织/租户账号模型的共同形状

| 平台 | 形状 |
|---|---|
| GitHub | 个人账户永远是登录主体；org 是共享容器（member/owner），team 嵌套级联；enterprise 居上管多 org |
| Google Workspace | domain 即租户边界；OU 下发策略；管理员角色（超管/预置/自定义）可授用户或群组 |
| Vercel | 个人账号 + 多 team(scope)，team switcher；Team ID 唯一不可变；成员邀请+审批 |

**共同形状**：**user（人）是一等实体，org 是容器，membership 是带角色的关联表，资源挂 scope；个人 scope 与 org scope 并存**。最小借鉴：members + org + membership（owner/member 起步），不做嵌套 team。

## 4. 自建 vs 买（IdP）

- 自建（用户名密码+服务端 session）：起步最快无外部依赖；密码重置/2FA/会话安全自己扛；BFF 模式下风险可控
- 现成 IdP：**Keycloak**（Java，企业标准最重）、**Authentik**（Python，UX 好，多容器+PG）、**Authelia**（Go 单二进制+SQLite 最轻，偏反代认证）、**Zitadel**（Go，原生多租户 org 模型，需 PG）
- 轻量首选 Authelia；要多租户+全家桶且接受多一个服务 → Zitadel

## 5. 企业 IM 登录接入（主路径）

三家本质都是 **OAuth2 授权码变体**：前端拿 code → 后端用应用凭证换 access_token → 拉用户信息。

| | 凭证 | 企业标识 | 登录形态 | 身份字段 |
|---|---|---|---|---|
| 企微 | corpid/secret/agentid | corpid | 企业内网页授权（code→userid）；Web 扫码 qrConnect | userid、unionid |
| 飞书 | app_id/app_secret | tenant_key | 扫码登录+应用内免登（JSSDK code） | open_id（应用内）/union_id（跨应用） |
| 钉钉 | appKey/appSecret | corpId | 扫码 OAuth2 回调+企业内免登 requestAuthCode | userid（企业内）、unionId |

**identity 映射关键字段**：unionid（跨应用识别人）、手机号、邮箱。
**通用架构**：`users` + `identities(provider, provider_uid, user_id)` 两张表；一个 user 挂多个 identity（换 IM = 登录后补绑，凭手机号/邮箱或人工确认合并）；identity 唯一性在 provider（+corp 范围）内。
**租户级配置**：每租户存自己的 corp_id/app_key/secret（org_im_config 表）——「租户自带 IdP 凭证」，同一 provider 名下按 tenant 隔离。

## 来源

- OAuth 2.1 draft-17: datatracker.ietf.org/doc/html/draft-ietf-oauth-v2-1
- Auth0 Organizations: auth0.com/docs/manage-users/organizations/using-tokens
- GitHub orgs: docs.github.com/en/organizations/collaborating-with-groups-in-organizations/about-organizations
- Google Workspace: knowledge.workspace.google.com/admin/users/about-administrator-roles
- Vercel: vercel.com/docs/accounts
- 企微: developer.work.weixin.qq.com/document/path/91025（网页授权）、qrConnect
- 飞书: open.feishu.cn（access-token、union-id 文档）
- 钉钉: open.dingtalk.com/document/orgapp/scan-qr-code-to-log-on-to-third-party-websites
