---
name: web-search
description: 联网搜索与网页阅读。回答涉及最新信息、时效数据、网上事实核查时使用;先搜后读,搜到的 URL 用 web-reader 取全文。
---

# 联网搜索(web-search)

什么时候用:
- 用户问「今天/最近/最新」类时效问题
- 需要核实网上事实、查文档、查版本号
- 本地知识不够,需要外部信息补全

## 搜索:web_search_prime

要点:
- `search_query` 控制在 70 字以内,像搜索框那样写关键词,别写整句
- `location`:面向中文场景传 `cn`
- `search_recency_filter`:时效问题按需传 `oneDay` / `oneWeek` / `oneMonth` / `oneYear`
- `search_domain_filter`:只想要某站点结果时传域名(如 `docs.python.org`)
- 摘要不够用再开 `content_size: high`(更全但更贵)

## 阅读:webReader

搜索结果只有摘要时,挑最相关的 1-3 条 URL 用 webReader 取全文:
- 默认返回 markdown,保留链接与结构
- 页面很大时加 `with_links_summary: true` 先看链接结构,再精读需要的段落

## 配合姿势

1. 先 web_search_prime 拿候选列表
2. 挑相关信息密度最高的 1-3 条 URL,webReader 读全文
3. 综合后回答,附来源链接
