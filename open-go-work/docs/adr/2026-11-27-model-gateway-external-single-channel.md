# ADR-014 · 模型通道收敛:外部 LiteLLM 单通道强制

日期:2026-11-27 · 状态:已接受(7 个决策点用户拍板,等开工令) · 前置:ADR-009(模型网关全时在线)

## 背景

1. **直连是唯一活路,网关备而未用。** CC 子进程经全局
   `~/.claude/settings.json` 直连 bigmodel anthropic 端点(LM 码/GLM 编码套餐);
   ADR-009 决定的"本地 litellm 子进程全时在线"实际未兑现——litellm 进程未运行,
   `model_config` 三别名(glm-5.3 / glm-5.3-flash / glm-5.4)只服务于未启动的本地网关。
2. **存在静默降级路径。** `claude_runner._assemble`:网关未运行 → ERROR 日志 +
   回落默认模型直连。"必须走网关"类要求在该代码形态下不成立。
3. **新诉求。** 用户已有现成外部 LiteLLM 服务(URL + master key);后续要接
   DeepSeek、Kimi;模型要支持"全局可用 / 指定项目可用"两级范围。

## 决策

### D1:外部端点模式,单通道强制

`.env` 三项:`OGW_GATEWAY_MODE=external` + `OGW_GATEWAY_URL` + `OGW_GATEWAY_KEY`。
`LitellmGateway` 增加 external 形态:base_url/api_key 直返外部端点,启动只做
health probe(3 次退避),不起本地子进程;`local` 模式保留为回滚开关。
所有 CC 会话的模型请求 100% 经网关,无第二条路。

### D2:砍直连分支,砍静默降级

`_assemble` 删除 `direct_model` 通道与"网关未运行降级直连";网关不可用抛
`GatewayUnavailableError`(快速失败 + UI 系统状态红灯)。子进程 env 显式覆盖
继承自 settings.json 的全局直连变量,杜绝"漏注回落"。

实施记录(2026-11-27 发版实查补):仅靠子进程 env 注入不够——CC CLI 启动时
会用 user settings(`~/.claude/settings.json`)的 env 块**反向覆盖**父进程
继承的 `ANTHROPIC_*`,exec 时 environ 正确、进程内生效值仍被改回直连端点
(对照实验:网关零记账)。修复:网关通道 spawn 的 argv 追加
`--settings <服务数据目录>/cc-gateway-settings.json`(只含 env.ANTHROPIC_*
两键,0600,内容随 url/key 差异刷新)——`--settings` 优先级高于 user
settings,网关变量在 CLI 内部钉死;key 走文件不进 argv(ps 不可见)。
D6 保留的人工 CLI 直连不受影响(不经项目 spawn 链路)。

### D3:GLM 套餐委托网关持钥

LM 码从项目侧(model_config 注入 / settings.json)迁至外部 LiteLLM 的模型配置;
CC 侧零 provider 密钥。套餐计费主体不变,LiteLLM 是持钥代调层。

### D4:多 provider 接入 = 配置行为,不是开发行为

外部 LiteLLM 配模型 + `model_config` 插行(enabled=1)→ 前端选择器自动出现
(数据源 `/api/models`→model_config,routes.py:2044),server 零代码。
别名规范 `{provider}-{版本}`,与 LiteLLM `model_name` 逐字符一致。
协议差异(OpenAI / anthropic 兼容端点)由 LiteLLM 吸收,CC 永远只说
Anthropic Messages 协议。

### D5:项目 × 模型三层表关系

```
model_config(全局注册:+is_global +provider)
  × project_model ★新(UNIQUE(project_id,model_id);is_enabled 授权/关闭、
    is_default 项目默认,部分唯一索引保每项目至多一)
  × chat_session.model_alias(弱引用,不加 FK)
```

可见性三句话:`enabled=0` 总闸下架;`is_global=1` 默认全员见、项目可单关;
`is_global=0` 默认不可见、仅授权项目可见。解析链:
`会话手选 > 项目默认 > 全局默认 > env 兜底`;`changeModel` 越权 400。
存量三行 glm 迁移后自动 `is_global=1`,行为零变化。

### D6:边界——明确不做

- LiteLLM 侧配全量模型,不按项目分 key / 不映射 team 体系(按项目计费隔离才演进)
- 不做 per-provider 自动降级换脑:模型选择是用户语义,故障就报错
- `settings.json` 全局直连配置保留:人工 CLI 手用仍直连,与项目 spawn 链路(env 覆盖)互不影响

### D7:回滚

`OGW_GATEWAY_MODE` 删掉或改 `local` 即回现状;D5 表结构 downgrade 一条可回。
代码改动全部可逆,不引入不可降级的数据格式。

## 后果

**正**:CC 侧零密钥(暴露面最小化);接新 provider 零代码;换套餐 key 只改
LiteLLM 一处;项目级模型治理(私货/关闭/默认)有唯一真相表;故障可见不静默。

**负**:外部 LiteLLM 不可达 = 全站 CC 不可用(单点前移到网关,以快速失败 +
状态红灯 + MODE 开关缓解);多一跳转发延迟(同区域可忽略);别名对齐成为
运维纪律(不一致 = 404,验收必查)。

**后续**:一期实施(env 三项 + external 分支 + 砍降级 + 启动自检);
二期接 DeepSeek/Kimi(纯配置)+ 前端 provider 分组 + 用量报表加 provider 维度。
完整设计与验收清单见 `deliver/2026-11-26-litellm-mandatory-gateway-plan.md`(v3)。
