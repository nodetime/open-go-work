# ADR-007 · CC 会话 id 由平台派生(--session-id 接管出生证)

- 日期:2026-10-12 · 状态:已批准(方案定稿,实施待排期)
- 背景:CC 会话 id(cc_session_id)现状由 **CC 自己生成**——平台起会话不
  带 id,CC 内部起 UUID,经 result 事件带回,平台事后读回存进
  `chat_session.cc_session_id`(回写锚点)。这留下三个结构性弱点:

  1. **锚点窗口期**:db 会话与 CC 会话的映射在「跑完一轮」之后才建立;
     期间服务重启/进程死亡,锚点永久丢失(2026-10-12 真实事故:热 plan
     后台任务随重启被杀,plan_request.session_id 已锚但聊天会话线断链)。
  2. **转录路径事后可知**:审计、监控、rewind 定位都依赖
     `~/.claude/projects/<cwd>/<sid>.jsonl`,spawn 前无法预知。
  3. **无统一命名空间**:id 是 CC 内部的随机产物,平台侧任何确定性
     规则(多通道同线、跨实例对账)都无从谈起。

  能力实锤(2026-10-12 验证):CC 原生支持 `--session-id <uuid>`
  (help 原文:Use a specific session ID for the conversation, must be
  a valid UUID)——出生证可以由平台签发。

## 决策

新会话的 id **由平台生成并经 `--session-id` 注入**;已有会话续跑语义
不变,仍走 `--resume`。两者是两个口:**出生证与回程票**,不同时使用
(规避未知组合语义)。

- D1 派生规则:一期 `uuid4()`;二期留 `uuid5(namespace, 项目+通道+日期)`
  确定性派生口(审计可读,同日多线需加序号,暂不做)
- D2 防撞纪律:派生后、spawn 前预检 `transcript_path(cwd, sid)` 不存在;
  存在(概率天文级低)即重派。两进程写同一转录 = 数据事故,零成本防
- D3 锚点先行:`ensure_current` 建会话时若平台派了 id,db 锚点在
  **spawn 之前**写入——锚点窗口期消失
- D4 runner 契约:`run()` 增 `new_session_id` 参数,spawn argv 追加
  `--session-id <uuid>`(不带 --resume);池以 sid 为键的机制不变,
  指纹计入「首建/续跑」形态
- D5 兼容面:rewind(--resume 语义)、usage 扫描(路径规则)、微信/Web
  双通道、热审批(独立新会话同样由平台派)全部零破坏;存量会话照旧
- D6 来源留痕:chat_session 加 `sid_origin` 列('cc' 存量默认 /
  'platform' 平台派)——迁移可观测、排障分流(谁签发的)、二期若上
  uuid5 确定性派生可扩枚举;ALTER TABLE 零迁移成本
- UUID 选型:uuid4 一期(标准库零依赖)/ uuid5 二期留口(确定性审计,
  同日多线需序号)/ uuid7 不选(标准库没有,时间有序的索引收益在此量级
  ≈0)——对比细表见补章分享(uuid-origin-choice)

## 后果

- 正面:映射先行、转录路径可预知、平台掌握命名空间;plan-8 类断链事故
  的根因消失
- 代价:runner/process_message/plan hot 三处接线 + 防撞预检;CC 若收紧
  `--session-id` 校验(合法 UUID 已强制)需跟版本
- 关联:细案与架构选择见
  docs/superpowers/specs/2026-10-12-platform-session-id-design.md;
  原理图(HTML)随 spec 交付
