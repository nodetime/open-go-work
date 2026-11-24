# 平台派生 CC 会话 id · 方案设计(ADR-007 细案)

日期:2026-10-12 · 状态:已批准待实施

## 一、问题:三个结构性弱点都源于「id 不是我们的」

```
现状(CC 自产):
  平台起会话(不带 id)→ CC 内部 uuid4 → 跑完一轮 result.session_id 带回
  → 平台读回存 chat_session.cc_session_id(锚点)

  弱点① 锚点窗口期:首轮没跑完之前,db↔CC 映射不存在;
        重启/进程死亡 = 锚点永久丢(10-12 plan-8 断链事故)
  弱点② 转录事后可知:rewind/审计/监控都要等 id 回来才能算路径
  弱点③ 无命名空间:平台任何确定性规则(多通道同线/对账)无从落地
```

## 二、能力实锤

`claude --help` 原文(2026-10-12,CC 2.1.296):

```
--session-id <uuid>   Use a specific session ID for the
                      conversation (must be a valid UUID)
```

与 `--resume` 的分工:**--session-id = 出生证(新会话定身份);
--resume = 回程票(已有会话续跑)**。二者不同时使用——组合语义未文档化,
规避而非试探。

## 三、架构选择(细化)

| 维度 | A 平台派生 uuid4(采纳) | B 维持 CC 自产 | C uuid5 确定性派生 |
|---|---|---|---|
| 锚点先行 | ✓ spawn 前入库 | ✗ 跑完才有 | ✓ |
| 转录预知 | ✓ | ✗ | ✓(规则可读) |
| 改动面 | runner+消息编排 3 处 | 零 | A 基础上再+派生规则 |
| 风险 | 防撞(预检兜底) | — | 同日多线要序号,复杂 |
| 定位 | **一期落地** | 退化路(开关) | 二期留口 |

裁决:**A 先行,C 留口,B 是天然回退**(不派 id 就是 B,零成本回退路径)。

## 四、目标时序(新)

```
ensure_current 建会话
  ├─ 会话已有 cc_session_id?→ 老路径(--resume),一切不变
  └─ 没有 → 平台 uuid4 派新 id
        ├─ 预检 transcript_path(cwd, sid) 不存在(存在→重派,防双写)
        ├─ db 锚点先行:save_cc_session(会话, 新id)   ← 窗口期消失
        └─ runner.run(prompt, new_session_id=sid)
              spawn: claude -p --session-id <sid> --input-format …
              (池以 sid 为键;指纹含「首建」形态)
后续轮:平台带 sid → run(session_id=sid) → --resume <sid>(不再带 --session-id)
```

## 五、改动清单(预估半天)

| 层 | 改动 | 测试 |
|---|---|---|
| ports.ClaudeRunner | run() 增 `new_session_id: str \| None = None` | 契约文档 |
| infrastructure/claude_runner | 首建 spawn argv 追加 --session-id(不带 --resume);指纹计入 | argv 断言、指纹断言 |
| application/process_message | 首轮无锚时派 id+预检+先锚,再 run(new_session_id=) | 派生/预检/先锚单测 |
| application/plan_service | create_hot 同款(独立新会话也平台派) | 单测 |
| infrastructure/transcript | transcript_path 已有,预检复用 | 已覆盖 |
| 存量 | 不动:rewind/usage/微信双通道/热审批降级链全兼容 | 全量回归 |

## 六、纪律与风险

- **防撞是硬纪律**:预检存在即重派;绝不与现存转录同 id(双进程写一份
  jsonl = 数据事故)
- CC 升级若收紧 --session-id(当前仅强制合法 UUID):版本探测点挂在
  现有 cc_version 体检上
- 派 id 失败(极端)→ 落回 B(CC 自产),功能不因新能力退化
- 隐私不变:转录仍在本地磁盘,sid 规则不引入外部信息
