"""公开订阅页(服务端直出 HTML):扫码加好友 -> 发口令 -> 轮询开通状态。

不走 React 管理台(那边有 KeyGate 登录);此页必须匿名可达,故留在 API 层直出。
零前端依赖:内联 CSS + 原生 fetch 轮询,微信内置浏览器友好。
"""
from __future__ import annotations

import json

_PAGE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>开通微信推送</title>
<style>
  :root {{ --ink:#1a1f2e; --sub:#5a6274; --accent:#1d5bbf; --line:#e5e8ef; }}
  * {{ margin:0; padding:0; box-sizing:border-box; }}
  body {{ font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;
         color:var(--ink); background:#f7f8fb; line-height:1.7; }}
  .card {{ max-width:420px; margin:0 auto; padding:40px 24px 56px; }}
  h1 {{ font-size:22px; margin-bottom:4px; }}
  .lead {{ color:var(--sub); font-size:14px; margin-bottom:24px; }}
  .step {{ background:#fff; border:1px solid var(--line); border-radius:12px;
           padding:18px; margin-bottom:14px; }}
  .step h2 {{ font-size:15px; margin-bottom:8px; }}
  .step p {{ font-size:13px; color:var(--sub); }}
  .qr {{ display:block; width:200px; height:200px; margin:10px auto; border-radius:8px;
         border:1px solid var(--line); background:#fff; object-fit:contain; }}
  .qr-missing {{ width:200px; height:120px; margin:10px auto; border:1px dashed var(--line);
                border-radius:8px; display:flex; align-items:center; justify-content:center;
                color:var(--sub); font-size:12px; }}
  .code {{ font-size:34px; font-weight:700; letter-spacing:10px; color:var(--accent);
           text-align:center; margin:12px 0 4px; font-family:ui-monospace,monospace; }}
  .tip {{ text-align:center; font-size:12px; color:var(--sub); }}
  .state {{ margin-top:22px; padding:14px; border-radius:12px; text-align:center;
            font-size:14px; background:#fff; border:1px solid var(--line); }}
  .state .dot {{ display:inline-block; width:8px; height:8px; border-radius:50%;
                 margin-right:8px; background:#f0a020; animation:pulse 1.2s infinite; }}
  .state.ok {{ border-color:#bfe3cd; background:#f0f9f2; }}
  .state.ok .dot {{ background:#0a7d3f; animation:none; }}
  @keyframes pulse {{ 0%,100% {{opacity:1}} 50% {{opacity:.3}} }}
  footer {{ margin-top:26px; text-align:center; font-size:11px; color:var(--sub); }}
</style>
</head>
<body>
<div class="card">
  <h1>开通微信推送</h1>
  <p class="lead">两步搞定,以后新内容自动送到你微信</p>

  <div class="step">
    <h2>① 扫码加机器人好友</h2>
    {qr_html}
  </div>

  <div class="step">
    <h2>② 给机器人发送下面的口令</h2>
    <div class="code">{code}</div>
    <p class="tip">长按可复制 · 发送后此页自动变成开通成功</p>
  </div>

  <div class="state" id="state"><span class="dot"></span>等待发送口令…</div>
  <footer>由 wx-rot-cc 提供 · 不打扰,随时发消息可退订</footer>
</div>
<script>
const code = {code_json};
const el = document.getElementById('state');
async function poll() {{
  try {{
    const r = await fetch(`/api/subscribe/status/${{code}}`);
    if (r.ok) {{
      const d = await r.json();
      if (d.state === 'active') {{
        el.classList.add('ok');
        el.innerHTML = '<span class="dot"></span>✅ 开通成功!请回微信查收,新内容会自动推送';
        return;
      }}
    }}
  }} catch (e) {{ /* 网络抖动,下一轮再试 */ }}
  setTimeout(poll, 2500);
}}
poll();
</script>
</body>
</html>
"""


def render_subscribe_page(code: str, qrcode_url: str) -> str:
    qr = (
        f'<img class="qr" src="{qrcode_url}" alt="机器人二维码">'
        if qrcode_url
        else (
            '<div class="qr-missing">管理员尚未配置机器人二维码<br>'
            '请在微信中搜索机器人号添加</div>'
        )
    )
    return _PAGE.format(code=code, qr_html=qr, code_json=json.dumps(code))
