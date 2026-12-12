# 飞书 IM 域设计(扫码接入)

状态:已与用户对齐(2026-12-11)。群内响应范围:默认所有人,可配置为仅授权人。

## 目标

- 管理台点一下"接入飞书",飞书扫码确认,机器人即创建并绑定,把机器人拉进群或私聊即可指挥数字员工。
- 控制面不需要公网回调地址(用飞书长连接收事件),本地开发机同样可用。
- 复用现有 IM 主链路(聚合、按发送者分道、斜杠指令、审批、交付回执),不复制第二套。

## 非目标(本期)

- 不做 Lark 国际版的专门适配(SDK 会识别租户品牌并切域,仅记录 brand,不单独测试)。
- 不做每租户多机器人(第三期);不做飞书审批卡片按钮(第二期);主动推送(定时任务结果、交付文件)暂只走微信。
- 不迁移到官方新包 lark-channel-sdk:只依赖稳定的 `lark_oapi.ws.Client` 与 IM OpenAPI。

## 决定

1. **扫码**:SDK `lark_oapi.register_app`(OAuth 设备授权,`accounts.feishu.cn/oauth/v1/app/registration` 的 init/begin/poll)。
   `addons` 预置事件 `im.message.receive_v1` 与发消息、读群消息等权限;`create_only=True`。
   返回 `client_id/client_secret/user_info(open_id,tenant_brand)`;`open_id` 即**所有者**。
2. **收消息**:`lark_oapi.ws.Client` 长连接,放独立 daemon 线程(SDK 带模块级事件循环且 `start()` 永久阻塞,
   必须在线程内导入与构造);事件回调只做适配,经 `loop.call_soon_threadsafe` 投进主循环的入站队列。
3. **渠道抽象**:`InboundMessage.channel`(缺省 `ilink`,老代码零变化);`RoutingReplier` 按 `msg.channel`
   分发到各渠道的 `LedgeredReplier`(回执账本的 channel 字段本就预留)。
4. **发送者键**:飞书会话键 = `feishu:{chat_id}`(单聊与群聊同形),所以 `/切换`、当前项目、会话续接
   对每个飞书会话各自独立,与微信 sender 语义一致。`context_token` 存被回复消息的 `message_id`。
5. **群内响应范围**(本设计唯一的产品决策):
   - `group_scope = everyone`(默认):群里任何人 @机器人 都执行。
   - `group_scope = allowlist`:仅所有者 + 白名单 open_id 执行;其余人 @ 时回一句"无权限"(同一会话 10 分钟内只提示一次)。
   - 单聊:`everyone` 时任何人可私聊;`allowlist` 时仅所有者+白名单。
   - 群里**只响应 @机器人**(`mentions` 含本机器人 open_id),未 @ 的群消息一律忽略。
6. **去重**:按 `message_id` 的有界 LRU(飞书长连接重投时可能重复)。
7. **归属**:绑定时记录当前登录用户的 tenant/owner(`resolve_personal_ownership`);飞书会话首次建出的「默认」项目
   补上同一归属,避免 NULL 租户项目在多租户列表里失踪。
8. **凭证**:`feishu_binding` 表(新迁移 e027)。`app_secret` 入库、接口永不回显、日志脱敏。
9. **处理中提示**:飞书没有"正在输入",对触发消息加"处理中"表情,回复后撤掉(失败静默)。
10. **回复格式**:`post` 消息的 `md` 标签渲染 markdown;超长按 3500 字分段发送。

## 模块划分

```
modules/feishu/
  domain/       policy.py(授权纯函数) message.py(事件→入站适配纯函数) binding.py(值对象)
  application/  registration_service.py(扫码状态机) inbound_service.py(去重+授权+投递) ports.py
  infrastructure/ store.py(feishu_binding) gateway.py(ws 线程 + 回复器 + 注册包装)
  api/          routes.py
```

## 接口

- `GET  /api/feishu`                       绑定状态 + 策略 + 连接态
- `POST /api/feishu/register/start`        开始扫码,返回 `{state, qr_png_data_uri?, expires_in}`
- `GET  /api/feishu/register/status`       轮询:`idle|waiting|scanned|bound|expired|denied|error`
- `POST /api/feishu/register/cancel`
- `PATCH /api/feishu/policy`               `{group_scope, allowlist[]}`
- `DELETE /api/feishu`                     解绑(停长连接、删凭证)

## 风险

- SDK 线程/事件循环交互:先用假事件做线程隔离测试,再接真连接。
- 官方文档未写明:是否需企业管理员审批、个人版飞书差异——真机扫码时核对,结果回填本文。
- 扫码后机器人默认无群权限的可见性:事件订阅需应用版本发布,`register_app` 的 addons 路径已含,但需真机确认。

## 实现状态(2026-12-11)

已落地(均有测试,后端 2076 / 前端 379 + DOM 27):

- 扫码接入:`register_app` 包装、状态机、二维码(SVG)、接口、管理台「设置 > 账号与通道 > 飞书」卡片。
  已对真实飞书服务端验证到「拿到扫码链接」(`open.feishu.cn/page/launcher?user_code=...`,1 小时有效);扫码确认之后的真机环节待用户实测。
- 消息来回:长连接收事件(线程隔离)、去重、群内 @ 才响应、授权策略(默认所有人,可切仅授权人)、分段 markdown 回复、
  「处理中」表情;贯穿真实 `ProcessMessage` 的端到端测试。
- 文件来回:入站图片/文件/富文本内嵌图片下载到暂存区(与微信附件同路径);出站交付文件按渠道推送
  (≤10MB 图片走图片消息,其余走文件消息,≤30MB),重启补告与交付推送经 `RoutingSender` 按会话渠道路由。
- 渠道抽象:`InboundMessage.channel`、`RoutingReplier`、`RoutingSender`、交付回执按渠道落账。

参考实现:`res/openclaw-lark`(官方 OpenClaw 飞书插件)、`res/oapi-sdk-python`、`res/oapi-sdk-python-demo`(均为本地克隆,已被 git 排除)。

仍待真机验证(官方文档未写明):

1. 扫码确认页是否需要企业管理员审批;个人版飞书是否可用。
2. `BOT_SCOPES` 中的权限名是否都被飞书确认页识别(未知名会被忽略):`im:message.reactions:write_only`、`im:resource` 尤其需要确认。
3. 长连接 `stop()` 是尽力而为(SDK 无公开停止接口):解绑后旧连接靠世代号丢弃事件,线程在进程重启时才彻底消失。

后续:审批卡片按钮(第二期)、每租户多机器人(第三期)、音频/视频消息、`/api/send` 管理接口的飞书支持。
