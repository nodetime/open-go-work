# 单机拓扑(open-go-work)

## 进程树

```
systemd --user
└── open-go-work.service(uvicorn,FastAPI 单进程,端口 8300)
    ├── Bridge daemon 线程(iLink SDK 长轮询:微信收发)
    ├── SenderLanes(每微信联系人一条 FIFO 协程道)
    ├── MessageAggregator(ADR-008 合并窗:20s 固定/3 条封轮)
    ├── CC 长驻池(ADR-004:claude CLI 子进程,stdin 流式,空闲回收)
    ├── LiteLLM 网关子进程(可选,--extra gateway 才有)
    └── APScheduler(定时任务)
```

## 端口

| 端口 | 用途 |
|---|---|
| 8300 | 唯一服务口:API + 前端静态(server 自动托管 ../web/dist) |
| 4000 | LiteLLM 网关(可选;无条目时整体 off) |

## 数据流(一条微信消息的旅程)

```
微信 → iLink 网关 → Bridge(适配值对象)→ asyncio.Queue
  → Aggregator(20s 窗合并)→ Lanes(排队/串行)
  → ProcessMessage(落账→路由→技能包→模型解析)
  → CC 池子进程(cwd=项目工作区)→ jsonl 事件流
  → turn_event 落库 → 网页时间线 / 回复 → 微信
```

## 数据落位(apps/server/data/,全部不入 git)

| 路径 | 内容 |
|---|---|
| creds.json(+.sync) | iLink 登录凭据(绑定微信后生成;丢了=重新扫码) |
| open-go-work.db | 主库:消息流水/轮次事件/项目/会话/方案/审批 |
| schedule.db | 定时任务库 |
| litellm.yaml | 网关生成配置 |
| work/pN/ | 各项目工作区(三流:uploads/deliver/tmp/repos) |

## systemd 要点(踩坑结晶)

- **PATH 必须显式带 nvm bin**:systemd 干净环境找不到 claude CLI(unit 模板已固化)
- **graceful-shutdown 120**:在途 CC 轮的排干窗口,不许改小
- 日志:`journalctl --user -u open-go-work -f`
