# 钉钉 IM 域设计(扫码接入)

状态:2026-12-12 与用户对齐(沿用飞书域的做法)。参考实现:`res/dingtalk-openclaw-connector`(官方生态连接器)、
`res/dingtalk-stream-sdk-python`、`res/openclaw-channel-dingtalk`。

## 目标

- 管理台点一下"接入钉钉",钉钉扫码确认,自动创建机器人应用并绑定;把机器人拉进群或私聊即可指挥数字员工。
- 不需要公网回调地址(Stream 长连接)。语音消息自带转写文字,不依赖第三方识别。

## 决定

1. **扫码**:`POST https://oapi.dingtalk.com/app/registration/{init,begin,poll}`(设备授权;官方文档未公开,出处为
   连接器源码,已对真实服务端验证)。`source` 填我们自己的标识 `open-go-work`(实测被接受,不冒用别家产品标识)。
   poll 的 `status`:WAITING / SUCCESS(带 client_id、client_secret)/ FAIL / EXPIRED。授权码有效期 7200s。
   **扫码结果不含扫码者 ID**,所以没有"所有者"概念。
2. **收消息**:`dingtalk_stream.DingTalkStreamClient`(纯 asyncio,有正式 `stop()`),直接跑在主事件循环的任务里。
   回调必须立刻 ack:处理丢给独立任务,不在回调里等业务。
3. **会话键**:单聊 `dingtalk:u:<staffId>`,群聊 `dingtalk:g:<openConversationId>`。开放接口主动发送,单聊要 staffId、
   群聊要 openConversationId,键里带类型才能无库反查地主动发。
4. **回复**:优先 sessionWebhook(消息自带、约 2 小时有效、无需 token,markdown);缺失或过期退回开放接口
   (`robot/oToMessages/batchSend`、`robot/groupMessages/send`,`x-acs-dingtalk-access-token`)。
5. **语音**:`content.recognition` 即转写文字,按文字处理并回显「🎤 听到的是」;没有转写则提示改发文字。
6. **文件**:入站 `downloadCode` + `robotCode` → `robot/messageFiles/download` 得 downloadUrl 再下载;
   出站 `oapi.dingtalk.com/media/upload` 得 media_id,再发 `sampleFile`(图片 `sampleImageMsg` 需公网 URL,故统一走文件)。
7. **处理中**:`robot/emotion/reply`「思考中」贴在用户消息上,回复后 `emotion/recall`。
8. **群权限**:同飞书。`group_scope = everyone`(默认)| `allowlist`(仅白名单 staffId);群里钉钉只推送 @机器人 的消息。
   无权限回复里带对方 staffId,方便管理员复制进白名单。
9. **凭证**:`dingtalk_binding` 表(迁移 e028);client_secret 入库,接口不回显,日志脱敏。
10. **兜底**:同样提供"手动填写 Client ID / Client Secret"(用已有应用),先真连一次钉钉校验再入库。

## 风险与已知边界

- 扫码接口官方未公开,可能变动;落地页路径是 `registration/openClaw`,页面文案带 OpenClaw 字样(本质是创建同类机器人应用)。
- 钉钉应用需要机器人能力与 Stream 模式;扫码创建的应用已满足,手动填已有应用时需用户自己在开发者后台开启。
- 回复过期/重启后无 sessionWebhook:用开放接口主动发送,依赖应用有"机器人发送消息"权限。
