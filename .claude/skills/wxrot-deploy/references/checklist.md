# 新机部署清单(12 步,供人与数字员工双读)

前置:一台 Ubuntu 22.04+/Debian 12,能出网,有 python3。

## 全新部署

- [ ] 1. 克隆仓库:`git clone git@github.com:nodetime/open-go-work.git`(私有,部署钥先配好)
- [ ] 2. 走查:`python3 deploy/bootstrap.py --dry-run`(确认将执行的动作符合预期)
- [ ] 3. 实跑:`python3 deploy/bootstrap.py`(依赖只装缺的;新机会装 uv/nvm/claude CLI)
- [ ] 4. 起草配置:`apps/server/.env` 已自动复制——公网必改 `OGW_ADMIN_KEY`(强随机 32+)与 `OGW_ADMIN_PASSWORD`
- [ ] 5. 体检:`python3 deploy/doctor.py` 全绿(12 项)
- [ ] 6. 浏览器开 `http://<ip>:8300/` → 登录 → 「绑定微信」扫码(机器人号)
- [ ] 7. 微信发一句「你好」——收到「✓ 收到,等你说完」即链路通
- [ ] 8. (可选)反代/HTTPS:`deploy/nginx.conf` 模板 + 证书
- [ ] (可选 9)网关:`cd apps/server && uv sync --extra gateway`,模型目录加条目

## 迁移机器(老机 → 新机)

- [ ] 1. 新机走全新部署 1-5 步(**先不扫码**)
- [ ] 2. 老机停服:`systemctl --user stop open-go-work`(优雅排干)
- [ ] 3. 三件套搬走:`apps/server/data/` 整目录 + `~/.config/open-go-work/` + (unit 由新机 bootstrap 重生成,不搬)
- [ ] 4. 新机起服 → doctor 第 12 项应显示「已绑定」(creds 迁移即免扫码)
- [ ] 5. 微信实测一轮

## 发版 / 升级

- [ ] `python3 deploy/update.py`(pull+sync+build+restart+验证一杆到底)
- [ ] 人工复核验证关卡输出:build 指纹 == 目标 commit,health OK
