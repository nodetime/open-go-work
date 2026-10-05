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

### 批次 4 候选——时区 + 高优 API(小而急,用户可感)✅ 已修(725b322→3de67e4)
- ~~A1 [high] /api/messages created_at 裸 UTC 慢 8 小时~~ → ISO 带偏移
- ~~A2 [medium] SessionItem.updated_at 非 ISO 且 UTC~~ → 同口径
- ~~A3 [medium] /api/usage today 时区混用~~ → to_display 统一基准
- ~~E1 [medium] chat has_attachments 恒 False~~ → 与微信链同语义
- ~~E2 [medium] grant 已开通并入 404~~ → 拆 409/404
- ~~E3 [low] lstrip 字符集误 422~~ → removeprefix
- ~~E6 [low] limit 无上下界~~ → Query ge/le
- ~~D1 [high·批次2回归] /plan 卡片被轮询顶掉~~ → prompt 带 /plan 前缀 +
  mergeTurns 在途乐观段保护(顺修 D5)+ adoptServerTurns plan 重挂(dcbac5c)
- ~~G8 [medium] mergeTurns 零测试~~ → 抽 lib/turns.ts,node --test 5 例锁定

### 批次 5 候选——OSS 域
- B1 [high] sharer 不注 OSS_SHARE_ENV,业务分享用 skill 内嵌旧 .env(本机双 .env 已处触发态);admin 测试通路绿、业务静默用旧 AK,失效即静默降级截断且无告警。修法:抽公共 run_cli 统一 env/PYTHONPATH 注入(连带修 B7 覆盖式 PYTHONPATH)
- B2 [high] install "后台"实为事件循环内同步 subprocess.run(timeout=300),pip 期间全服务冻结 → create_subprocess_exec
- B3 [medium] python3.12 硬编码与 USER_SITE 动态承诺矛盾 → 统一 USER_SITE
- B4 [medium] save 四值无校验,换行可注入额外 env 行 → 白名单正则
- B8 [low] env 先 0644 后 chmod 竞窗 → O_CREAT 即 600
- B5 [low] test 按"连通/OK"文案判定;B6 [low] 前端轮询吞错不收敛 + 双击 409

### 批次 6 候选——三流搬运语义
- C1 [medium] plan 链附件不搬运,暂存区清理后 plan 轮 Read 失败(_make_plan 先 adopt 再拼)
- C2 [medium] 防覆盖 exists→rename 非原子,同秒并发静默覆盖 → O_EXCL 或名字掺随机
- C3 [medium] rename 跨设备无兜底 → shutil.move
- C6/G2 [high] 三流播种只在 IM 链,Web-only 项目 AGENTS.md/三流目录永不建 → projects_create 时 seed
- C4 [low] symlink 混入 uploads;C5 [low] 命名三套并存;C7 [low] 项目名换行注入 AGENTS.md

### 批次 7 候选——chat-sync / 前端
- D1 [high·批次2回归] /plan 卡片被轮询 adopt 顶掉,审批按钮消失,每次必现 → mergeTurns 保留/重挂 plan 对象;plan 轮 prompt 带 /plan 前缀
- D2 [high] 中文输入法组合中 Enter 误发(isComposing/229 未查)——手机+中文主场景必踩
- D3 [high] 「加载更早」双路径失效:histLimit 自我重置 + 轮次路径假 affordance
- D4 [high] 发送失败只还原文本不还原附件 chips
- D5 [medium] 双端并发乐观 user 闪失;D6 [medium] 轮询回调无 alive 守卫串台;D7 [medium] 超 200 事件旧轮消失(before_seq 分页);D8 [medium] executing 未渲染+复制空文本;D9 killRunning 不查 res.ok;D10 切项目附件不清;D11 models 保活陈旧;D12 三处下拉不一致;D13 iOS 键盘遮挡(viewport interactive-widget);D14 CC 版本下拉 onClick iOS 不触发;D15 Settings 死条件;D16 OssCard 保存无 busy;D17 失败气泡残留;D18 upload 401 不走 KeyGate

### 批次 8 候选——安全加固
- F1 [medium] 上传内容注入零防线:AGENTS.md 可被持久投毒 + oss-share pub 任意绝对路径外泄 AK/SK → 附件数据/指令隔离呈现、AGENTS.md 哈希基线、pub 限 deliver/
- F2 [medium] tool_result 明文落库无脱敏(密钥模式 redact)
- F3 [medium] 公网管理台默认鉴权空转(admin_key 默认空)+ QR 端点无鉴权 → 无 key 仅绑 127.0.0.1、QR 补 _admin
- F4 [low] markdown 自动加载远程图

### 批次 9 候选——交付回执(维度2 旧账)
- H1 [medium] 失败/超时轮 outbound_id 恒 NULL,回执闭环只盖成功路径
- H5 [medium] 悬挂 sending 行:崩溃/重启/取消无善后,/api/send 接不住 CancelledError(H6)
- H7 [medium] 命令/菜单/Plan 等单段式回复孤儿回执 source 错标
- H8 [medium] turns 视图轮内多条 text 事件重复累加 deliveries
- H9 [low] _WxAlerter 第三 IM 出口未收编
- H2 [medium] seq 分配原子性是隐式约定;H3 [low] 坏行零日志;H4 [low] tool_use 摘要 repr

### 测试补齐(维度10,穿插各批次)
- G1 [high] adopt_uploads 零单测(搬运语义:C1-C4 修复时一起锁)
- G3 [high] plan 执行轮不落事件流(approve 后时间线消失;plan 行补 web 会话 id)+ IM _make_plan 不传 recorder
- G4 空 prompt 422 / attachments 白名单 / 回注 ±180s 窗口 / OSS 四件套(save 600/掩码/test 留痕/install 拒并发)/ plan failed 终态 / abort 端点 / 上传 413+basename

## 复核记录

- 2026-10-05 批次2 落地后由 code-review 复核,发现回归 1 + 缺口 6,已于同日批次 2/3 修复
- 维度6/7/10 三路独立交叉命中"急停+降级重跑复合",批次 3 修复
- 2026-10-05 深夜撞车:另一会话(p1-5f)并行做批次4 与手机端 Load failed
  修复,其 git add 误将本会话工作区改动(turns.ts/ChatPage)一并带走提交
  (7e1d2d7/3de67e4);经核对带走的是完整终版,双端门禁在库状态重跑全绿,
  dcbac5c 补齐 tests/turns.test.ts。教训:并行会话共用一个仓库时,
  提交前先 git status 认领工作区,或分 worktree
