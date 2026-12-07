---
name: zhihu-read
description: 读知乎链接(问题页/单条回答/专栏)——机器通道自动降级,读不到时引导用户用微信 30 秒人肉授权。用户消息里出现 zhihu.com 链接、或说"看看这个知乎回答"时使用。
---

# zhihu-read · 知乎链接读取

知乎 2026 年的反爬格局(2026-10-03 全通道实测;2026-10-12 增补:有效 z_c0 可破 API 锁,别重复踩):

| 通道 | 问题页 | answer 直链 | 备注 |
|---|---|---|---|
| **api.v4 + 有效 z_c0** | [PASS] feeds 两步走 | [PASS] 详情端点 | **首选通道**;香港 IP 风控也拦不住,可翻页全量 |
| 智谱 webReader | [PASS] 首屏高赞全文 | [FAIL] 500(偶发恢复) | 无 cookie 时的活通道;sort_by=created 参数已失效别试 |
| 知乎 api.v4 裸(无 z_c0) | — | [FAIL] 40353 need_login | 全锁 |
| Jina Reader(r.jina.ai) | [FAIL] 安全验证页 | [FAIL] | 对知乎整体无用 |
| 本地 Playwright | [FAIL] 40362 | [FAIL] | 香港机房 IP 被整体标记,IP 不换无解 |
| curl 裸抓 / WebFetch / Wayback | [FAIL] | [FAIL] | 空壳/域名策略/无存档 |

**API 两步走(2026-10-12 实测打通,cookie 从凭证中心读)**:
1. feeds 拿回答清单:`GET /api/v4/questions/{qid}/feeds?limit=5`(带 `Cookie: z_c0=…` + 浏览器 UA + Referer 指回问题页)→ 拿 `target.id` 列表与作者/赞数;**include 里写 content 无效,feeds 不给正文,别白费劲**
2. 逐个拿正文:`GET /api/v4/answers/{aid}?include=content,excerpt,voteup_count` 同 cookie → `content` 是带标签 HTML,剥 `<[^>]+>` 即纯文
   - cookie 存:平台凭证中心 `~/.config/open-go-work/credentials.json` 的 `zhihu_zc0`(老位置 `~/.claude/.zhihu-cookie` 兼容)
   - 取值不回显,只进 shell 变量:
     `Z=$("${OGW_SKILL_PYTHON:-python3}" -c 'import json,pathlib;print(json.loads((pathlib.Path.home()/".config/open-go-work/credentials.json").read_text()).get("zhihu_zc0",""))')`
     然后请求带 `-H "Cookie: z_c0=$Z"`
   - feeds 带 `paging.is_end=False` 时 offset 翻页,不受首屏 2-3 条限制

3. **评论(2026-10-12 实测通,老 v4 端点)**:`GET /api/v4/answers/{aid}/comments?limit=20&offset=0&status=open&sort_by=hot` 同 cookie → 根评论全量(paging 翻页,is_end=True 即拉完);`common_counts` 是前台显示口径,data 里常比它多(含答主自回复)。楼中楼:`GET /api/v4/comments/{id}/replies`(评论对象 reply_count>0 时;端点标准形态,尚未验到正例)

## 执行流程

### 第一步:解析 URL 形态

- `zhihu.com/question/{qid}` → 问题页,直接走第二步 a
- `zhihu.com/question/{qid}/answer/{aid}` 或 `zhihu.com/answer/{aid}` → 单回答,**剥出 qid** 走第二步 b
- `zhuanlan.zhihu.com/p/{pid}` → 专栏,按第二步 a 试(专栏反爬与回答不同,没实测过,先试了再说)
- 带不带 share_code/utm 参数对结果无影响,统一剥掉

### 第二步:webReader 读取

a. **问题页**:`webReader(url="https://www.zhihu.com/question/{qid}", retain_images=false)`
   → 拿到问题标题 + 默认排序前 2-3 个高赞全文(upvoteCount/commentCount 在 metadata 里)

b. **单回答**:先按 a 读问题页,然后检查返回 metadata.url 数组里**是否含目标 aid**:
   - 含 → 目标回答就在首屏,正文已到手,直接交付
   - 不含 → 目标在"剩余 N 条"里,机器通道到此为止,进第三步

### 第三步:引导人肉授权(30 秒,按优先级给用户二选一)

前提:凭证中心无有效 z_c0,或 API 返回 401(cookie 过期,回去找用户换新)。

1. **微信打开链接 → 全选复制正文 → 粘贴回来**(最短);或**长截屏发图回来**(多模态可读图,长文更省事)
2. 想永久解锁:给 `z_c0` cookie(电脑浏览器登录知乎 → F12 → Application → Cookies → z_c0)
   - 拿到后请用户在管理台「设置 · 凭证中心」填入 zhihu_zc0(凭证中心会测活),不要自己写文件
   - 存好后此 skill 永远先走 API 两步走(见顶部),失败才落回 webReader

### 兜底(可选):搜索摘要级

open-websearch 的 bing 引擎搜问题标题,能拿到零散片段(高赞回答的句子会被索引)——只作线索定位,不当正文交付。

## 纪律

- 交付时如实标注:拿到的是"默认排序首屏高赞",不是全量;目标回答是否命中要点明
- answer 直链 webReader 偶发恢复(500 是渲染服务侧网络错误,非永久墙),隔天可重试一次,同日不重试第三次
- 用户提供 cookie 后,cookie 值永远不回显、不进日志、不写进任何会推送给第三方的产出
- 本地 Playwright 由平台技能运行时提供(`$OGW_SKILL_PYTHON -m playwright`,设置页一键补齐);对知乎无用(IP 风控),但对其他站是兜底渲染通道
- 依赖的内置插件:webReader 来自 zhipu-mcp、open-websearch 来自 web-search(两者需项目授权;未授权时跳过对应通道)
