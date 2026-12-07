---
name: one-take
description: 一条过——一条 yaml 进,一条成品演示片出(任意网页:真实操作+虚拟鼠标+人声配音+字幕,一镜到底零剪辑)。当用户要"做个演示视频/产品介绍视频/操作录屏/带配音的视频"时使用。
---

# one-take · 一条过

任意网页的演示片生产线:yaml 分镜进 → mp4 出(真实操作 + 注入 div 虚拟鼠标 +
TTS 配音 + 页内字幕)。与具体产品零耦合——换站点只换 yaml。

## 用法

```bash
# OGW_SKILL_PYTHON(技能脚本解释器)与 OGW_PACKS_DIR(内置插件根目录)由平台注入
ONE_TAKE="$OGW_PACKS_DIR/platform/skills/one-take/scripts/make_demo.py"

# 先干跑:验选择器(不烧 TTS/录制时间),逐步截图到 out/probe/
"${OGW_SKILL_PYTHON:-python3}" "$ONE_TAKE" 片.yaml -o /tmp/out --probe

# 正式出片
"${OGW_SKILL_PYTHON:-python3}" "$ONE_TAKE" 片.yaml -o /tmp/out
```

样片:`$OGW_PACKS_DIR/platform/skills/one-take/examples/open-go-work-chat.yaml`(录本平台对话页)。

## yaml 全量语法

```yaml
title: 主题                    # 备忘
url: https://any.site/         # 任意网站
width: 1280                    # 画幅(默认 1280x720;竖屏 720x1280)
height: 720
voice: zh-CN-YunxiNeural       # 音色:Yunxi 沉稳/Xiaoxiao 亲和/Yunjian 磁性
init_js: |                     # 可选:登录态/前置 localStorage
  localStorage.setItem('key','v')
storage_state: /path/state.json  # 可选:Playwright 登录会话复用(重登录站)
ignore_https_errors: true        # 可选:自签/内网证书
wait_until: domcontentloaded     # 可选:SPA 网络长连接时换掉 networkidle
settle: 1.2                      # 可选:load 后全局多等秒数
theme:                           # 可选:视觉主题,不配=中性墨色
  accent: "#2F5D50"              #   涟漪/强调色(配产品品牌色)
  caption_bottom: 11             #   字幕条高度 %(默认 11)
  caption_size: 24               #   字号
  caption_bg: "rgba(24,28,26,.78)"
steps:
  - say: 解说词                  # 每步必有:配音+字幕同文
    action: load                 # load=开页(首步);goto=中途跳页(跨页演示)
  - { action: scroll, y: 700 }   # 滚动运镜
  - { action: click, target: "button.cta" }
  - { action: type, target: "input", text: "关键词" }   # 逐字输入(有打字感)
  - { action: fill, target: "input", text: "..." }      # 整体填入
  - { action: press, target: "input", key: "Enter" }    # 键击(回车/快捷键)
  - { action: hover, target: ".card" }                  # 悬停(展开菜单类)
  - { action: select, target: "select", value: "v1" }   # 下拉
  - { action: check, target: "input[type=checkbox]" }
  - { action: wait, pause: 1.5 }                        # 纯解说停留
  # 每步可选:pause(额外停留秒) settle(本步专属等待) move_ms(鼠标移动时长)
```

`target` 是 Playwright 选择器:CSS / `text=登录` / `xpath=//a[1]` 都行。
光标系动作(click/type/fill/hover/select/check)统一镜头语言:
**鼠标 1.6s 缓动弧线移过去 → 涟漪 → 执行**。

## 时序模型(音画字幕锁死)

录制时记录每步字幕浮现的真实时刻,音轨按这些时刻拼装——字幕浮现的那一帧
就是该句开口的瞬间。步停留 = 配音时长 + 呼吸,不靠估算。

## 依赖(平台一键补齐)

playwright / edge-tts / pyyaml + ffmpeg + 中文字体:管理台「设置 · 浏览器自动化 · Playwright」
的「演示视频技能依赖」一键补齐(装进 `$OGW_SKILL_PYTHON` 的用户目录,缺 pip 自动补装)。
浏览器自动发现:ms-playwright 缓存(尊重 PLAYWRIGHT_BROWSERS_PATH)→ 系统 chrome。
有头/无头、默认音色读平台设置 `~/.config/open-go-work/pw.json`。
必须用 `$OGW_SKILL_PYTHON` 跑:会话 shell 里的 `python3` 是平台服务自己的环境,没有这些依赖。

## 工作流(Claude 自用)

1. 不熟的站先 `--probe` 干跑,看 probe 截图核对选择器与节奏
2. 深色底站点字幕区灰度检测会假阳性,验字幕用逐帧人眼
3. 出片后像素级/抽帧质检,经 oss-share 出链推微信

## 已踩坑(都已在代码里修掉)

| 坑 | 症状 | 根因 |
|---|---|---|
| 注入元素挂 head | 字幕中途消失 | head 节点不渲染,必须 append 到 body |
| 抽帧多输出共用输入 | 三"不同时刻"帧实为同帧 | `-ss` 要每帧独立一条 ffmpeg 命令 |
| 音画漂移 | 字幕/语音对不上 | 打点拼音轨,不用估算时长 |
| 强 https 站点 | ERR_CERT_COMMON_NAME_INVALID | yaml `ignore_https_errors: true` |
| 字幕整片不显示 | computed `bottom:-1718px` 飞出视口 | 占位符替换只出数字,`bottom:9` 无单位被浏览器丢弃——build_css 已补 `%`,自查注入元素 computed 样式即可定位 |
| scroll 当绝对位写 | 中途步全触底、画面不动 | `page.mouse.wheel` 是**增量**,y 写每步滚动量非目标位置 |
| add_init_script 注入 | window.__demo undefined | document_start 时 body 为 null 抛异常;靠 load/goto 后 evaluate 补注(已内置) |
