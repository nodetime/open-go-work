"""移动端机型矩阵巡检:9 机型 × 8 视图,断言 JS 错误/横向溢出/关键锚点。

断言三件:
  ① pageerror = 0(JS 零异常)
  ② scrollWidth ≤ innerWidth + 1(零横向溢出)
  ③ 发送钮(chat 视图)右缘 ≤ 视口右缘
输出:fail 清单 + 每机型 chat 截图(fail 额外截对应视图)。
"""
import os

from playwright.sync_api import sync_playwright

KEY = os.environ.get("OGW_ADMIN_KEY", "")
BASE = "http://127.0.0.1:8300"

DEVICES = {
    "iPhone SE 3": dict(vw=375, vh=667, dpr=2),
    "iPhone 16": dict(vw=393, vh=852, dpr=3),
    "iPhone 16 Pro": dict(vw=402, vh=874, dpr=3),
    "iPhone 16 Pro Max": dict(vw=440, vh=956, dpr=3),
    "iPhone 17": dict(vw=402, vh=874, dpr=3),
    "iPhone 17 Pro Max": dict(vw=440, vh=956, dpr=3),
    "Pixel 8": dict(vw=412, vh=915, dpr=2.625),
    "Android 360": dict(vw=360, vh=780, dpr=3),
    "iPhone 13(基准)": dict(vw=390, vh=844, dpr=3),
}
VIEWS = ["chat", "settings", "projects", "models", "overview", "messages", "schedules", "packs"]

fails = []
with sync_playwright() as p:
    b = p.chromium.launch()
    for name, d in DEVICES.items():
        ctx = b.new_context(
            viewport={"width": d["vw"], "height": d["vh"]},
            device_scale_factor=d["dpr"],
            is_mobile=True, has_touch=True,
            user_agent=("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) "
                        "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1"),
        )
        pg = ctx.new_page()
        errors = []
        pg.on("pageerror", lambda e: errors.append(str(e)[:100]))
        # 首航只落 key 与项目(URL 路由化后 / 会重定向走,reload 不再回 /)
        pg.goto(BASE + "/")
        pg.wait_for_timeout(900)
        pg.evaluate("k => localStorage.setItem('open-go-work_key', k)", KEY)
        pg.evaluate("pid => localStorage.setItem('open-go-work.chatProject', pid)", "2")
        pg.reload()
        pg.wait_for_timeout(1800)
        for view in VIEWS:
            # URL 路由化:视图直达 /{view}(深链由服务端 SPA fallback 兜底),
            # 不再靠 open-go-work.view + reload 切视图
            pg.goto(f"{BASE}/{view}")
            pg.wait_for_timeout(1800)
            m = pg.evaluate("""() => ({
              sw: document.scrollingElement.scrollWidth,
              iw: window.innerWidth,
              send: (() => { const b = [...document.querySelectorAll('button')]
                  .find(x => x.title === '发送' || x.getAttribute('aria-label') === '发送')
                  const r = b?.getBoundingClientRect(); return r ? Math.round(r.right) : null })(),
            })""")
            overflow = m["sw"] > m["iw"] + 1
            send_out = view == "chat" and m["send"] is not None and m["send"] > m["iw"]
            status = "✓"
            if errors or overflow or send_out:
                status = "✗"
                fails.append((name, view, f"js={len(errors)} 溢出={m['sw']}-{m['iw']} 发送出界={send_out}"))
                pg.screenshot(path=f"/tmp/matrix-{name.replace(' ', '_')}-{view}.png")
            if view == "chat":
                pg.screenshot(path=f"/tmp/matrix-{name.replace(' ', '_')}-chat.png")
            print(f"{name:18s} {view:10s} {status} sw={m['sw']}/{m['iw']}" + (f" send={m['send']}" if view == "chat" else ""))
        ctx.close()
    b.close()
print("\n=== FAIL 清单 ===" if fails else "\n=== 全矩阵通过 ✅ ===")
for f in fails:
    print(" ", f)
