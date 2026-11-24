# ADR-009 · 模型网关全时在线(依赖固化 + 手动启停)

日期:2026-10-18 · 状态:已接受(用户拍板:平台启动就启动网关)

## 背景

网关启动钩子(`main.py` startup → `gateway.start()`)**代码一直存在**,但从未真正
生效:litellm 是 optional 依赖(`[project.optional-dependencies] gateway`),机器上
没装,`start()` 里 ImportError 探测直接落 `off`。用户在设置页看到「litellm 未安装」、
版本解读只能走直连通道降级。

连带发现两个坑:

1. **发版卸依赖**:deploy/update.py 的 `uv sync --group dev` 不带 `--extra gateway`,
   而 uv sync 是精确同步——就算手动装上 litellm,下次发版会被静默卸掉。
2. **思考型模型烧预算**:解读直连通道 `max_tokens=2000`,GLM 思考过程先耗预算,
   2000 全烧在 thinking 块上(`stop_reason=max_tokens`、零 text 块),返回空串且
   不报错——用户点「翻译」看到空白报告。

## 决策

1. **依赖落位**:本机 `uv sync --group dev --extra gateway` 安装;update.py 第③步
   固化 `--extra gateway`(部署即生产,网关是生产要件)。
2. **启动即拉起**:沿用既有 startup 钩子,不再引入「懒启动」概念——依赖在,钩子在,
   网关就在。无启用条目仍零变化直落 `off`(升级安全不变)。
3. **手动启停**:`POST /api/gateway/start|stop`(幂等,start await 到状态结算,最长
   约 30s 健康等待);模型页网关状态条加「启动/停止」按钮(desktop/mobile 同源
   shared.gwPower),`off`+已启用 或 `failed` → 启动,`running` → 停止;启动落空
   给明确提示,不再硬编码「litellm 未安装」(依赖装好后该文案误导)。
4. **直连通道兜底**:max_tokens 2000 → 16000(实测 end_turn、正文 2766 字);端点
   空正文不再静默,回明确 error。直连是网关故障时的降级通道,保持修好。

## 代价(知情接受)

- 服务启动多一步网关健康等待(最长 30s,litellm 常态秒级就绪)。
- litellm[proxy] 依赖较重,uv sync 安装阶段变慢。

## 后果

- CC 消息链路默认经 `127.0.0.1:4600` 网关中转(多 provider、模型切换从网关走),
  网关不在时降级直连——两条通道都有实测兜底。
- 解读/翻译类功能网关优先,网关不可用走 Anthropic 兼容直连。
- 相关提交:dbf79b3(直连空报告修复)、cc5007c(启停按钮 + extra 固化);
  验证:发版后 build 指纹核对通过,本轮 CC 进程 `ANTHROPIC_BASE_URL=127.0.0.1:4600`。
