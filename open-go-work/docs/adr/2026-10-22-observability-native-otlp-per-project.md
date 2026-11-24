# ADR-010 · 观测回 CC 原生 OTLP 每项目直打(去 collector/Pilot 中间层)

日期:2026-10-22 · 状态:已接受(用户拍板:方案 B,不新增独立 otel 组件)

## 背景

观测栈三天内经历四代演进,本文记录最终定型与每一代的取舍依据:

| 代 | 架构 | 结果 |
|---|---|---|
| V1 | langfuse hook(SDK 直推) | 两层树(Turn→Generation),v3 上因 body.id 静默丢全废 |
| V2 | CC 原生 OTLP 直打(每项目 key) | 三层树落库 ✓,但语义不如 Pilot 富 |
| V3 | LoongSuite Pilot 基座 + 单池回灌 | 五层树 ✓(ENTRY/AGENT/STEP/LLM/TOOL),但全部项目数据混入一个 Langfuse 项目 |
| V4 | Pilot + OTel collector 按 `open-go-work.project` 属性路由 | 每项目专属 Langfuse 项目 ✓,但引入两个常驻组件(Pilot daemon + collector 容器) |

V4 路由链实测打通(项目按 open-go-work.project 精确分流),但用户审视后否决:**不新增独立 otel 组件**。

## 原因(用户决策依据)

1. **组件负担**:Pilot daemon(常驻 node)+ collector 容器,个人运维面不划算;机器内存 7G 已紧张
2. **规模化矛盾**:Pilot 多实例方案(每项目一个 daemon)每项目 +100M 常驻,20 租户即爆,与「个人资源有限、不上 K8s」的既定基调(ADR-008 前置讨论)冲突
3. **隔离语义反而更优**:CC 原生 OTLP 的鉴权头是**进程级**(平台 spawn 时注入),每项目 CC 天然带自己的 key 直打自己的 Langfuse 项目——连 daemon 都不共享,更贴合租户隔离的长期方向
4. 富语义(Pilot 五层树/Skill 归因/内容捕获)当前无真实消费方,不为远期收益付当期成本

## 结论

**回归 V2:CC 原生 OTLP 每项目直打**,链路:

```
项目N 的 CC 进程 ──(OTLP http/json + Basic keyN)──→ Langfuse「N · 项目名」
```

- 观测开关 = 建 Langfuse 项目(id·名称锚定)+ 发密钥入凭证中心 + 写项目 env 直打 8 键
- 上报跟随开关:关闭/删除写 `LOONGSUITE_PILOT_ENABLED=0`?否——该键属 Pilot 链路;**V2 下关闭即撤全部直打键**(进程 env 消失 = CC 遥测无目标 = 不上报),语义天然成立
- 组件退役:collector(otel-router)容器删除;Pilot daemon 停用 + hooks 从全局 settings 摘除(配置留档,未来 Skill 级审计需求出现可一键复活)

## 动作清单(执行记录)

1. [x] collector 停用:`~/services/otel-router` down(镜像/配置留档)
2. [x] Pilot 停用:daemon stop/disable + 全局 hooks 摘除(`~/.claude/settings.json`)
3. [x] 平台代码:`_observability_apply` 恢复建项目+发 key+直打 8 键;`_observability_state` 链接指锚项目;`langfuse_collector_project_id` 配置保留但不再使用(兼容已部署 .env)
4. [x] 数据对齐:三个项目锚/密钥对齐存量 Langfuse 项目(「1 · 默认」「2 · e2e-check」「3 · demo-app」),2/3 密钥入凭证中心
5. [x] 测试回归 + 发版

## 遗留与复活路径

- **Pilot 复活**:`~/.loongsuite-pilot` 全套保留;unit override(config.json 的 otlpTrace/passthrough)留档;全局 hooks 注册在 git 外,复活时重新 `loongsuite-pilot start` 即自动重部署
- **collector 复活**:`~/services/otel-router` 的 config.yaml(含 open-go-work. 路由表生成脚本逻辑)留档;相关踩坑全部记录于 rootless 运维手册与本 ADR
- Pilot 上游相关 issue 存档:#272(endpoint 强拼 /v1/traces)、#283(restart stale correlation);OTel routing 前缀写法演进(官方推荐 context-qualified path)

## 踩坑存档(V4 排查全程,防复发)

rootless 容器→宿主走公网回环(host-gateway 不通)/ 单文件 bind mount inode 陷阱(force-recreate)/
OTel config 手改必崩(程序化整写)/ Pilot `spanAttributePassthroughPrefixes` 重写 config 时易丢 /
OTTL 裸 `attributes[...]` 有 auto-rewrite 警告 / **验证落库唯一标准是 CH 计数,HTTP 200 不算**
