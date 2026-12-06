# 模型网关配置表驱动设计(model_config 为事实源,config.yaml 为种子兜底)

日期:2026-12-06
状态:第一步已实施(STORE_MODEL_IN_DB 开关+DeepSeek 迁 DB 验证中),控制台同步器待做

## 0. 一句话

界面操作的模型配置一律写 SQLite `model_config` 表并同步进网关 DB(热生效零重启);
网关侧「DB 里没有的回落读 config.yaml 种子」——config.yaml 就是一张静态种子表,不再手工双维护。

## 1. 为什么改(用户实报的 400)

现状是**两本账**:

| 账本 | 谁写 | 网关认不认 |
| --- | --- | --- |
| 界面「模型配置」→ SQLite `model_config` | 控制台 CRUD | ❌ 网关根本不读它 |
| `/home/admin/services/litellm/config.yaml` | 我手工 vim | ✅ 唯一事实 |

用户在界面配好 DeepSeek 发对话,网关 model_list 里没这条 → 400
`Invalid model name passed in model=deepseek-flash`。错的不是模型名(官网证实
`deepseek-flash` 就是官方现行名,V4.1-Flash;另一个是 `deepseek-v4-pro`),
是**界面的账本没有通道进网关**。

## 2. 目标架构(三层)

```
┌─ 控制台界面(模型配置页)
│    保存/删除/启停
▼
┌─ SQLite model_config(事实源,已有表)          ← 界面操作优先写这里
│    id/alias/litellm_model/base_url/api_key/enabled/context_window/...
▼
┌─ 同步器(服务端新增,~100 行)
│    CRUD 后调 litellm 管理 API:
│      POST /model/new     新增/更新(热生效)
│      POST /model/delete  删除/停用(热生效)
│    认证:master_key(只进内存,不落日志)
▼
┌─ ogw-litellm 网关(STORE_MODEL_IN_DB=True)
     运行时模型 = DB(wxrot-gw-pg postgres) ∪ config.yaml 种子
     DB 有的用 DB(界面配的);DB 没有的回落 config 种子(GLM 三条)
```

要点:
- **不换网关、不加中间件**,litellm 原生支持这套(`STORE_MODEL_IN_DB` 环境变量
  打开 /model/new 等管理端点,模型写它自己的 postgres,与 config.yaml 的
  model_list 合并对外服务)。今天已实测:开关没开时 /model/new 明确报
  `Set 'STORE_MODEL_IN_DB=True' in your env to enable this feature`。
- **零重启**:同步器走管理 API,网关热加载新模型;重启网关模型也不丢(DB 持久)。
- **改 config.yaml 种子才需要重启容器**——种子只留基础模型,日常不动它。

## 3. 各层职责与数据流

### 3.1 控制台(已有,微改)
- 保存模型 → 写 `model_config` 成功后,同一事务外调同步器(见 3.2);
  同步结果回显:绿点「网关已生效」/ 黄点「已保存,网关同步失败,将自动对账」。
- 删除/停用同理(停用 = /model/delete 下架,行保留可再启用)。

### 3.2 同步器(apps/server 新模块 `infrastructure/gateway_sync.py`)
```python
def sync_model(row) -> None:      # 新增/更新:POST /model/new(幂等,重复加报 409 可忽略)
def unsync_model(alias) -> None:  # 下架:POST /model/delete
def reconcile() -> Report:        # 对账:model_config(enabled=1) vs GET /v1/models
```
- master_key 从网关 config.yaml 读或服务端环境变量,**永不回显、不进日志**。
- 网关不可达时不阻塞界面保存(先落账,黄点标记,等对账兜底)。

### 3.3 对账(自愈)
- 触发:服务启动时一次 + 界面「立即对账」按钮(可选定时,默认不开)。
- 规则:表里 enabled 但网关没有 → 补 /model/new;网关有但表里没有/停用 →
  保留(可能是手工加在种子里或网关 UI 加的,不误删,只在界面提示差异)。
- 这样 config.yaml 里的 GLM 种子与表里 GLM 三条并存也不冲突(同名合并,
  litellm 视为同组多 deployment;如要单一来源见决策点 D2)。

## 4. 密钥与安全

- api_key/master_key 全程只在:SQLite 存储 → 同步器内存 → 网关 postgres。
- 界面回显沿用现状(掩码);日志与对账报告只记 alias 与结果。

## 5. 决策点(≤3)

| # | 问题 | 选项 | 推荐 |
| --- | --- | --- | --- |
| D1 | 保存时网关同步失败怎么办 | a) 界面报错并回滚保存 b) 先落账+黄点,靠对账自愈 | **b**(可用性优先,网关短暂不可达不该挡住配置) |
| D2 | GLM 三条种子要不要也迁进 DB,config.yaml 彻底不存模型 | a) 迁,统一从界面管 b) 留种子里当灾备兜底 | **b**(网关 postgres 挂了仍有 GLM 可用,正好演示「回落」语义) |
| D3 | 对账时机 | a) 仅启动 b) 启动+定时(每小时) c) 启动+手动按钮 | **c**(单机规模定时意义不大,手动兜底够用) |

## 6. 实施清单

今天已完成(2026-12-06):
- [x] 官网核实模型名:`deepseek-flash` / `deepseek-v4-pro` 为官方现行名;
      model_config id=4 已回正 deepseek-flash,id=5=deepseek-v4-pro;
      会话 model_alias 已迁回 deepseek-flash
- [x] compose.yaml 加 `STORE_MODEL_IN_DB=True`;config.yaml 清掉手加的旧名条目,
      回归纯种子表(GLM 三条+注释说明语义)
- [x] 热加+实弹脚本 `p1/tmp/gw_hotadd.py`(同步器雏形,日志 gw-dbmode.log)

待做(按决策点确认后):
- [ ] `infrastructure/gateway_sync.py`(sync/unsync/reconcile 三函数+单测)
- [ ] 模型配置路由挂同步(models CRUD 处调用,响应带 sync_state)
- [ ] 界面绿点/黄点状态显示+「立即对账」按钮
- [ ] 启动对账钩子(服务 startup event)
- [ ] specs 归档+CHANGELOG

## 7. 回滚

- 关开关:compose.yaml 去掉 environment 行,`docker compose up -d` 重建即回纯
  config.yaml 模式(DB 里的模型条目不生效但也不碍事)。
- 备份:config.yaml.bak-pre-dbmode(切换前状态)、.bak-ds(最早含错名版本)。
