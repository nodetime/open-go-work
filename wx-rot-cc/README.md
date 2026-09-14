# wx-rot-cc

微信 iLink 机器人桥接 Claude Code:把一个微信号变成微信群/私聊里的 Claude 机器人。

**Monorepo · 前后端分离**:后端 Python(轻量 DDD 四层 + TDD,不搞 CQRS),前端 React + TS + Tailwind + shadcn/ui。

```
wx-rot-cc/
├── apps/
│   ├── server/                 # 后端:FastAPI(uv 虚拟项目,平铺布局)
│   │   ├── src/                # 顶级模块直接平铺,无包名嵌套
│   │   │   ├── domain/         # 纯 Python:值对象、ReplyPolicy(零框架)
│   │   │   ├── application/    # 用例(ProcessMessage)+ 端口 Protocol
│   │   │   ├── infrastructure/ # iLink 桥接、claude CLI、oss-share、SQLite(SQLAlchemy 2.0)
│   │   │   ├── api/            # 薄路由 + Pydantic DTO
│   │   │   ├── main.py         # 组装根 + 前端静态托管
│   │   │   └── config.py
│   │   ├── tests/              # 单测 + 集成(内存 SQLite)+ 架构契约测试
│   │   ├── migrations/         # Alembic(env.py 随 WXROT_DB_PATH)
│   │   └── data/               # creds.json(iLink 凭据)+ wxrot.db(消息流水)
│   └── web/                    # 前端:Vite + React + TS + Tailwind v4 + shadcn
│       ├── src/{components,pages,lib}/
│       └── deploy/nginx.conf   # 独立 nginx 部署模板
```

## 消息流水(双向审计)

`message_record` 表:每条消息 = 入站(`in`,pending)一行 + 出站(`out`,replied/failed)一行,
出站通过 `in_reply_to` 关联触发它的入站;管理台直接读这张表。

## 快速开始

```bash
# 后端
cd apps/server && cp ../../.env.example .env  # 按需改
uv sync --group dev
WXROT_ADMIN_KEY=<密钥> uv run uvicorn wx_rot_cc.main:app --host 0.0.0.0 --port 8300

# 前端(开发)
cd apps/web && npm install && npm run dev      # /api 自动代理到 8300

# 前端(构建;server 检测到 ../web/dist 会自动托管)
cd apps/web && npm run build
```

首次绑定:浏览器开 `/` 登录 → 管理台自动出现「绑定微信」卡片 → 生成二维码 → 机器人小号扫码。

## 界面

| URL | 说明 |
|---|---|
| `/` | React 管理台:登录(admin/admin123)→ 状态卡 + 绑定/换绑微信(扫码) + 双向消息流水 |
| `/api/auth/login` `/api/status` `/api/messages` `/api/logout` | JSON API(写操作需 X-Admin-Key,由登录发放) |

独立 nginx 部署(替代 server 托管):见 `apps/web/deploy/nginx.conf`。

## 工程门禁(CI 即红线)

| 命令 | 门禁 |
|---|---|
| `uv run ruff check src tests` | lint |
| `uv run mypy src` | 类型(domain 层 strict) |
| `uv run pytest` | 30 个测试,含 `test_architecture.py` 分层契约(AST 锁死 api→application→domain 单向、上层不碰 infrastructure、domain 纯净) |

> 平铺多顶级包布局下 import-linter 需要单一根包,故分层契约以 pytest 架构测试实现,负向验证过(注入违规必红)。

后端启动:`uv run uvicorn --app-dir src main:app --port 8300`(虚拟项目,不安装自身)。

前端:`npm run build`(tsc 严格检查 + vite 构建)。

## 已知边界(如实)

- iLink 协议早期(SDK 0.3.5),接口可能变化
- **群聊支持待实测**:先私聊跑通,再拉测试群验证(`Bridge._on_message` 留有 TODO 适配点)
- 拉群前置:机器人号需与操作者互为好友
- `data/` 等同账号会话与审计数据,勿提交仓库(已 gitignore)
