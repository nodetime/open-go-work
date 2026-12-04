# ADR-016 · 审批桥会话归属与人机决策落库

## 背景

审批桥常驻全轮上线(ADR 位:`process_message._run_with_heartbeat` 默认挂桥、
`routes.py` chat 直调与 `/plan` 执行轮补挂——2026-12-04 两轮发版)后,实弹
暴露三个问题:

1. **按钮消失**:提问卡提交/取消按钮包在 `qa.ready`(每题答完)条件里,
   没答完时整个按钮区不渲染——用户视角"没有统一提交/取消";
2. **跨会话串卡**:会话 2 的提问渲染到会话 1 界面。根因三层叠加:
   桥全局单例 post 不带会话标识 → `ApprovalService` 纯内存表无归属字段 →
   前端 `<ApprovalCard />` 无过滤渲染全局列表;
3. **决策无底稿**:人机问答只在内存,服务重启即清零(在途卡变
   "审批记录不存在");多项目并行时"AI 问人"分散在各会话,没有统一
   决策的数据源。

需求方向(用户拍板,2026-12-04):提问卡体验对齐 CC 原生;审批带会话归属;
决策落 SQLite 库(全量保留),为迭代二「多项目统一决策台」备数据底稿。

## 决策

### D1:按钮常驻,取消=整轮拒绝(纯前端)

- 取消按钮**无条件常驻**:随时可点,`decide(deny, "用户取消了本次提问")`
  ——与 CC 原生 AskUserQuestion 的 Esc 取消同语义(本卡=一次 tool_use=整轮
  questions 全拒);
- 提交按钮**常驻但禁用**:`提交(N 题)`灰色展示、答完亮起,进度可感知;
- **不做多卡聚合**(决策点 1 拍板):模型一题一调时产生的多张卡各自提交
  取消——聚合按会话+时间窗有误伤风险,先观察常驻按钮后的实际体验。

### D2:会话归属——env 注入,桥透传(治串卡)

```
claude_runner._spawn(CC 进程)
  └─ env[OGW_CC_SID] = 平台会话 id        # 池/one-shot 共用,CC 自身无感
approve_bridge.py
  └─ post body + session_id = os.environ["OGW_CC_SID"]
ApprovalService.create(session_id, project_id, sender, tool_name, input)
  └─ 内存表条目带归属(桥侧 long-poll 仍走内存 Event,不进库等)
GET /api/approvals?session_id=xxx
  └─ 无参=全量(控制台视角保留);带参=单会话
前端 ApprovalCard
  └─ 只拉当前会话的 pending——串卡消失
```

- 归属来源:`project`/`session` 由平台解析(发消息时上下文在手),不信任
  桥自报以外的东西;桥只透传 env;
- 旧进程兼容:无 `OGW_CC_SID` 的桥 post,`session_id` 落空、API 归入
  "全局"——发版瞬间在途轮不炸。

### D3:决策落库表 `approval_decision`(事实底稿)

| 字段 | 说明 |
|---|---|
| id / session_id / project_id / sender | 归属四件套 |
| kind | question / plan / permission |
| tool_name / input(JSON) | 脱敏后完整载荷(questions/options/multiSelect 原样保留) |
| question_text | 冗余摘要:各题问题文本拼接(`[header] 问题` 竖线分隔)——决策台列表免解析 JSON、可直接 LIKE 搜索 |
| status | pending → decided / timeout |
| verdict | allow / deny |
| answer_message | 人的代答全文(选项拼接/多选/自由输入) |
| created_at / decided_at | 双时刻 |
| decide_source | web / wechat / auto_timeout / auto_plan_window |

- **写入时机**:桥 `create()` 即 INSERT pending;`decide()`/超时/计划窗口
  自动放行,UPDATE 终态——内存表与库表同事务语义(先内存唤醒桥,库表失败
  不阻塞裁决,记日志);
- **保留策略**(决策点 3 拍板):全量永久。人机决策频率低(年千级),
  分析价值随时间涨;
- 迁移:alembic 一张表,零数据回填(存量内存条目随发版清零,可接受)。

### D4:迭代二「统一决策台」只做视图,不改本层

凭 `approval_decision` 表直取:多项目 pending 聚合收件箱、逐条代笔回写、
历史分析(高频问题/超时率/代答挖掘)。**本期不碰**(决策点 2 拍板:微信
通道递提问卡也一并延后)——底稿在,视图层随时可加。

## 后果

- 提问卡体验:按钮常驻,取消语义与 CC 原生对齐,多题一卡一次提交;
- 串卡:会话归属全链贯通,重启后审批历史可查(库表),在途卡不再凭空消失;
- 桥增加一个 env 依赖(`OGW_CC_SID`),独立跑桥(脱离平台)时为空——
  属全局审批,行为与现状一致;
- 服务端多一次同步 INSERT(每次人机交互一次,频率低,SQLite 无压力);
- 前端审批拉取从全局改单会话,控制台全局视角靠无参 API 保留。

## 验收清单

- [ ] R1:两版(桌面/手机)提问卡——未作答时取消可点、提交灰色可见;答完提交亮起
- [ ] R1:取消后 CC 收到 deny+"用户取消",轮内所有问题不再追问
- [ ] R2:会话 A 在跑提问时,会话 B 界面零渲染;`?session_id=` 过滤生效
- [ ] R2:旧桥(无 env)post 不炸,归全局
- [ ] R3:`approval_decision` 表 alembic 迁移可重入;create 即 pending 行、
      裁决后终态行;重启后表内历史完好
- [ ] R3:multiSelect 的 input JSON 原样落库(迭代二可直接解析)
- [ ] 全量五连绿(ruff src+tests / mypy 全量 / pytest / 前端 build+test)
