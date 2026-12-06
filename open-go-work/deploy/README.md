# deploy/ —— open-go-work 单机部署资产(唯一事实来源)

> 全部脚本 **Python 标准库实现**:裸机有 python3 即可跑,无 shell 方言依赖。
> 数字员工视角的部署技能在 `.claude/skills/open-go-work-deploy/`(指挥层,复用本目录脚本)。

> **本地开发一键启动**见 [local/](local/)——仓库根 `./ogw up`,只填 `models.toml`。

## 命令

**第 0 步(前置)**:`python3 deploy/deps.py` —— 依赖检查+自动安装(缺则装,幂等;`--check` 只报告)

| 场景 | 命令 |
|---|---|
| 新机一键部署 | `python3 deploy/bootstrap.py`(幂等;`--dry-run` 先走查) |
| 发版升级 | `python3 deploy/update.py`(含验证关卡:指纹+health,失败自动吐 journal) |
| 体检排障 | `python3 deploy/doctor.py`(12 项,只读零副作用) |

## 目录

```
deploy/
├── deps.py                 # 依赖前置:检查+自动安装(python3/uv/node/claude CLI;bootstrap/update 内置调用)
├── bootstrap.py            # 新机:依赖(经 deps)→ sync → env → build → unit → 起服
├── update.py               # 升级:pull → sync → build → 迁移 → restart → 验证(is-active 不算数)
├── doctor.py               # 体检:python/uv/node/claude/venv/env/unit/服务/端口/health/指纹/数据/凭据
├── _common.py              # 公共库(仅标准库)
├── env.example             # 全量配置键样例(31 键;真实 .env 永不入 git)
├── systemd/open-go-work.service  # unit 模板(占位符 {{SERVER_DIR}}/{{UV_BIN}}/{{NODE_BIN}}/{{PORT}})
└── nginx.conf              # 反代模板(独立 nginx 部署用;默认 server 托管无需它)
```

## 前置

- Ubuntu 22.04+ / Debian 12,可出网
- `python3 ≥ 3.12`(其余依赖 bootstrap 自动补)
- 私有仓库克隆凭证(部署钥)
