# foundation-audit 战役账本

10 维度审查,2026-10-05 开打。前两日两度被会话中断;本日恢复 journal 存档、
补跑剩余 8 维度,全量 findings 落盘于此,后续批次照单销账。

## 已修(销账)

### 批次 1(981e7d5)
- [high] readline 超 16MB 行缓冲裸 ValueError 穿透挂死 → 捕获转明确失败
- [high] 带会话降级重跑 recorder 透传,同一 turn_no 混两份事件流 → 重开一轮

### 批次 2(5e3e8db)
- [回归] 16MB 错误落入会话过期重试分支,确定性失败整轮重跑 → ClaudeFatalError 分层
- [high] 降级重跑新轮缺 prompt 事件 → run() 降级分支重锚
- [medium] result 终态不落表,超 4000 字 web 回复刷新截尾 → 落账 + turns 取 payload 全文
- [medium] /api/plans 不落事件流,plan 问答时间线消失 → 接 recorder(注:引入 D1 前端回归,见下)
- [medium] chat 失败裸 500 → 502 + error 事件留痕
- [medium] recorder.begin 未包失败安全 → 开不了轮整轮不落账
- [low] hasattr 死防御化简;prompt 事件补 payload 全量

### 批次 3(4bc4ef1)
- [high×3 路交叉] 急停被降级重跑击穿(abort kill -9 → 换新会话复活)→ 信号终止归 FatalError
- [high] kill 后 await err_task 无超时可永久挂死(MCP 孙进程持 stderr)→ 10s 兜底
- [medium] OSError 裸穿异常族 → FatalError;is_error 终态当正常回复 → 按失败抛
- [medium] err_buf 无上限 / payload 落账无上限 → 256KB 各设上限(result payload 例外)
- [low] 网关降级 ERROR 每条消息一条 → 300s 节流;非法技能包归类 Fatal

## 待修(按批次排)

**批次 4-9 全部销账(2026-10-06)**:时区三连/API 语义(3de67e4)、D1 plan
卡片回归 + G8 turns 抽测(dcbac5c)、OSS 域(260b77c)、三流搬运 + G2
Web 播种(cab9b05)、前端 15 项 D 系列(49cb573)、安全加固 F 系列
(75f2cf0)、交付回执 H 系列(ce50ff0)。门禁:pytest 312 → 348,
web 12(timeline 合并 5 例),tsc/vite build 全过。

### 设计级待办(不修理由:语义/架构决策,非缺陷修复)
- F1 余项:AGENTS.md 哈希基线(每轮执行前校验变更)、oss-share pub
  限 deliver/ 内路径(需改 skill 侧 CLI);本批已落附件"数据非指令"
  隔离提示
- H1 失败/超时轮 outbound_id 恒 NULL:失败轮是否挂回执是回执语义
  设计(失败没有"送达"可回执),建议失败信息走 error 事件已有通道
- H7 命令/菜单/Plan 单段式回复孤儿回执 source 错标 "ack":单段式
  出站与 ack 语义需要一轮梳理后统一
- H9 _WxAlerter 第三 IM 出口未收编:需抽与 /api/send 同构的
  record_outbound 小工具,涉及告警链路测试基建
- G3 approve 执行轮不落事件流:plan_request 行需补 web 会话 id 列
  (schema 变更),配集成测试一起做
- G4 残余:回注 ±180s 窗口 / plan failed 终态 / abort 端点 / 上传
  413+basename 的专项用例(OSS 四件套与三流已在本批补齐)

### 测试补齐(维度10,穿插各批次)
- ~~G1 adopt_uploads 零单测~~ → 8 例锁定(批次 6)
- ~~G8 mergeTurns 零测试~~ → lib/turns.ts 5 例(批次 4b)
- ~~G2 Web 项目不播种~~ → store 层收敛 + API 测试(批次 6)
- ~~OSS 四件套零测试~~ → 7 例(批次 5)

## 复核记录

- 2026-10-05 批次2 落地后由 code-review 复核,发现回归 1 + 缺口 6,已于同日批次 2/3 修复
- 维度6/7/10 三路独立交叉命中"急停+降级重跑复合",批次 3 修复
- 2026-10-05 深夜撞车:另一会话(p1-5f)并行做批次4 与手机端 Load failed
  修复,其 git add 误将本会话工作区改动(turns.ts/ChatPage)一并带走提交
  (7e1d2d7/3de67e4);经核对带走的是完整终版,双端门禁在库状态重跑全绿,
  dcbac5c 补齐 tests/turns.test.ts。教训:并行会话共用一个仓库时,
  提交前先 git status 认领工作区,或分 worktree

## 追加(2026-10-06 用户实报)

- D7 回马枪:用户手机端向上拉看不到历史——轮次路径按钮被 D3 修复
  隐藏后无翻页入口。已修:/turns 暴露 before_seq + oldest_seq/has_more,
  前端轮次路径「加载更早」前插,mergeTurns 保留前缀旧轮不被轮询顶掉
  (含 1 例协议测试),349 绿。
