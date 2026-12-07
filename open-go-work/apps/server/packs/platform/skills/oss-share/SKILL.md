---
name: oss-share
description: Use when 用户要把文件、HTML、Markdown、报告或截图分享给外部人员/手机查看,需要公网可访问的临时链接——包括"分享出去""发个链接给他""手机上看看"等说法。不用于内网预览或长期静态托管。
---

# oss-share · 文件分享

## Overview

本机已配置 `oss-share` 命令:上传文件到阿里云 OSS 私有 bucket,输出带过期时间的签名 URL。任何项目的会话中直接调用即可,无需额外部署。

## 快速参考

| 需求 | 命令 |
|---|---|
| 分享任意文件 | `oss-share pub 文件路径` |
| 分享 Markdown(浏览器渲染) | `oss-share pub note.md --render` |
| 转 PDF 分享(点击即在线预览) | `oss-share pub 报告.html --pdf` / `oss-share pub 笔记.md --pdf` |
| 上传即永久公开 | `oss-share pub 文件 --forever` |
| 自定义有效期(秒) | `oss-share pub 文件 --ttl 3600`(敏感内容用短时效)|
| 对已有对象续期/重新出链 | `oss-share url 对象名 [--ttl N]` |
| 转永久公开 | `oss-share forever 对象名` |
| 撤销永久(转回私有) | `oss-share private 对象名` |
| 列出已分享(标注 [永久]) | `oss-share ls` |
| 撤回分享 | `oss-share rm share/20260914/文件名` |
| 检查配置连通 | `oss-share check` |

默认 TTL 7 天。敏感内容加 `--ttl 3600`(1 小时)或 `--ttl 86400`(1 天);分享完成后可主动 `rm` 撤回。

## 分享完成后的交互

把链接交给用户时,附一句:「默认 7 天有效,需要**永久公开**、**延长/缩短时效**或**撤回**随时说」。用户要永久时,先确认内容非敏感再执行(`forever` = 公共读,互联网任何拿到链接的人都能访问,且可能被搜索引擎收录);撤回永久用 `private`,已发出的公开链接即刻失效。

## 上传前必做检查(每次)

1. **扫描明文敏感信息**:密钥/token/密码、内网 IP、`.env` 内容、数据库连接串——HTML 是明文,拿到链接 = 拿到源码
2. **确认接收人**:链接会出现在聊天记录里,默认视为可转发,敏感内容用短 TTL
3. **md 必须加 `--render`**:裸传 `.md` 浏览器只显示纯文本

## Common Mistakes

排错前先查 [references/oss-pitfalls.md](references/oss-pitfalls.md)——实战踩坑实录(强制下载、签名失效、ACL 双层拦截等,症状→根因→解法)。

| 错误 | 后果 |
|---|---|
| 上传含 AK/SK 或 token 的报告 | 凭证泄露,链接无法真正"撤回"(别人可能已保存) |
| 忘记 `--render` 传 md | 对方看到纯文本,体验差 |
| 配置报错 `配置缺失` | `~/.config/oss-share/env` 未填写,提示用户填写,不要绕过 |
| bucket 报 NoSuchBucket | env 里 OSS_ENDPOINT 地域与 bucket 实际地域不一致 |
| `forever` 报 "Put public object acl is not allowed" | bucket 的「阻止公共访问」未关闭(OSS 控制台→数据安全),或 RAM 策略缺 `oss:PutObjectAcl` |
| 用户反馈"点开链接是下载不是预览" | OSS 默认域名对 **key 带 `.html/.htm` 后缀**的对象强制下载(防钓鱼;`response-content-disposition=inline` 覆盖无效)。脚本已自动去后缀规避;若用户 `--name` 显式带了 `.html` 后缀会复现此问题;治本需绑自定义域名 |

## 运行环境与依赖(Agent 自检用)

本 skill 是 open-go-work 平台内置能力(仓库 `apps/server/packs/platform/` 包内的 oss-share 技能),随平台安装、对所有会话常驻挂载:

| 层级 | 依赖 | 影响的功能 | 状态 |
|---|---|---|---|
| 核心 | `oss2` | 全部命令 | 平台依赖,随 `uv sync` 安装 |
| 渲染 | `markdown` | `--render` | 平台依赖,随 `uv sync` 安装 |
| PDF(可选) | `weasyprint` + libpango/libpangocairo + CJK 字体 | `--pdf` | 未内置(系统库较重),需要时另装 |

- `oss-share` 命令由平台注入 PATH(启动器 `apps/server/bin/oss-share`,解释器为平台服务环境),无需手动链接或 pip 安装
- 配置统一在 `~/.config/oss-share/env`:由管理台「设置 · OSS」卡片填写(AK/SK/bucket/endpoint),凭证中心轮换 AK 也写这里
- 自检:`oss-share check`;报「未找到配置」即提示用户去设置页填写,不要自行创建或绕过

配置查找:`$OSS_SHARE_ENV` → skill 内 `scripts/.env` → `~/.config/oss-share/env`。平台场景只用最后一处,不要在 skill 目录里放 `.env`(密钥不进仓库)。

## 失效兜底

`oss-share` 不可用(依赖缺失/配置空)时:如实告知用户需要先完成 OSS 配置,不要降级为 `python -m http.server` 暴露端口。
