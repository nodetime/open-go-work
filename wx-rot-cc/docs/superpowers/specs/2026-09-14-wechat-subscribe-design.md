# 微信订阅推送 · 设计稿

日期:2026-09-14 · 状态:已与用户对齐,随做随修

## 目标

任何人打开分享链接 → 扫码加机器人好友 → 发送订阅口令 → 系统拿到其
`from_user`(内部 id)+ `context_token` 并落库 → 此后 CC 可主动推送消息到其微信。

## 背景(为什么是口令)

iLink 协议:主动发消息必须带 `context_token`,而 token 只能由「对方先发来的消息」
携带,无法凭空生成;且 SDK 仅存内存 `_ctx_cache`,重启即丢。加好友二维码是机器人
同一个,无法区分扫码者,故用**口令绑定**:每个邀请生成唯一口令,页面引导用户把口令
发给机器人,`from_user` 与邀请精确配对。

## 数据模型(migration e003)

- `contact` 加列 `context_token TEXT DEFAULT ''`(消息到达即刷新,重启不丢)
- 新表 `subscription`:`code`(PK,4 位大写口令)、`sender`(绑定后填)、
  `display_name`、`state`(pending|active)、`created_at`、`bound_at`
- 新表 `app_setting`:`key`(PK)、`value`(机器人二维码 URL 等运营配置)

## 分层落点(遵守现有架构契约)

| 层 | 内容 |
|---|---|
| domain | 无新规则(订阅无策略逻辑,纯数据) |
| application/ports | `Subscription` 值对象 + `SubscriptionStore` Protocol;`SettingStore` Protocol;`ContactStore` 扩展 `save_token`/`get_token` |
| application | `SubscriptionFlow` 用例:消息文本命中 pending 口令 → 绑定 + 回执"开通成功" |
| infrastructure | repositories 三表实现;`Bridge._on_message` 顺手 `save_token`;`Bridge.send_text` 显式传库中 token(内存缓存丢后可自愈) |
| api | `POST /api/subscribe/create`、`GET /api/subscribe/status/{code}`(公开)、`GET /api/subscriptions`、`GET/PUT /api/settings/bot_qrcode`、`GET /s/{code}`(公开订阅页,服务端直出 HTML) |
| web | `SubscribeCard`(生成邀请/列表/复制链接/二维码配置),挂 AdminPage |

## 消息主流程变更

worker(`main.py`):先 `SubscriptionFlow.execute(msg)`(返回 True = 已处理,
跳过 Claude),再 `ProcessMessage.execute(msg)`。

## 主动发送

`POST /api/send?to=&text=`(既有端点)不变;`Bridge.send_text` 改为从
contact 表取 token 显式传入。发送失败且无 token 时,返回引导语让对方先冒个泡。

## 测试

- integration:三张表的 store 测试(内存 SQLite,沿既有惯例)
- unit:SubscriptionFlow(假 replier/ledger)
- 既有 30 测 + 架构契约(api→application→domain 单向等)必须全绿

## 已知边界

- iLink SDK 0.3.5 早期协议,token 可能过期:发送失败 → 降级提示
- 风控:通知类低频推送,避免营销内容轰炸
- 服务重启会断当前微信会话,发布需窗口期
