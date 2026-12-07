#!/usr/bin/env python3
"""one-take 主脚本:任意网页的演示片一条过。

链路:yaml 分镜 → 逐步 TTS(edge-tts)→ Playwright 逐步执行(虚拟鼠标/页内
字幕注入)→ recordVideo → 按时间轴打点拼音轨 → H.264 mp4。
主题(accent/字幕)可配,默认中性墨色;--probe 干跑只验选择器不出片。
详见 ../SKILL.md。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import yaml

# 中性默认:任何产品页面都不违和;accent 会被 yaml theme 覆盖
INJECT_CSS = """
:root{--demo-accent:%ACCENT%;}
#demo-cursor{position:fixed;left:0;top:0;z-index:2147483647;pointer-events:none;
  filter:drop-shadow(0 2px 4px rgba(0,0,0,.28));}
#demo-ripple{position:fixed;z-index:2147483646;pointer-events:none;width:18px;height:18px;
  border-radius:50%;border:3px solid var(--demo-accent);
  transform:translate(-50%,-50%) scale(.35);opacity:0;
  transition:transform .55s ease-out,opacity .55s;}
#demo-ripple.go{opacity:.95;transform:translate(-50%,-50%) scale(3.6)}
#demo-caption{position:fixed;left:50%;bottom:%C BOTTOM%;transform:translateX(-50%);
  z-index:2147483645;max-width:86%;padding:11px 28px;border-radius:12px;
  background:%CAP_BG%;color:#fff;font:500 %C SIZE%px/1.55 -apple-system,"PingFang SC",
  "Noto Sans SC",sans-serif;letter-spacing:.4px;text-shadow:0 1px 2px rgba(0,0,0,.35);
  border:1px solid rgba(255,255,255,.22);
  box-shadow:0 6px 28px rgba(0,0,0,.5),0 0 0 1px rgba(0,0,0,.35);
  opacity:0;transition:opacity .22s;pointer-events:none;white-space:pre-line;}
#demo-caption.on{opacity:1}
"""

INJECT_JS = """
(() => {
  if (window.__demo) return;
  const cur = document.createElement('div');
  cur.id = 'demo-cursor';
  cur.innerHTML = '<svg width="22" height="30" viewBox="0 0 22 30">'
    + '<path d="M2 1 L2 24 L8 18.5 L12.5 27.5 L16 26 L11.5 17 L19 16.5 Z" '
    + 'fill="#fff" stroke="#1F2A26" stroke-width="1.6" stroke-linejoin="round"/></svg>';
  const cap = document.createElement('div');
  cap.id = 'demo-caption';
  const st = document.createElement('style');
  st.textContent = %CSS%;
  document.head.append(st);
  document.body.append(cur, cap);   // 必须挂 body:head 里的节点不渲染
  let x = innerWidth * 0.62, y = innerHeight * 0.38;
  const place = () => { cur.style.transform = `translate(${x}px,${y}px)`; };
  place();
  window.__demo = {
    async move(sel, ms = 1600) {
      const el = document.querySelector(sel);
      if (!el) return false;
      const r = el.getBoundingClientRect();
      const tx = r.left + r.width / 2, ty = r.top + Math.min(r.height / 2, r.height - 6);
      const x0 = x, y0 = y, t0 = performance.now();
      const arc = Math.min(Math.hypot(tx - x0, ty - y0) * 0.14, 42);
      await new Promise(done => {
        const step = now => {
          let p = Math.min((now - t0) / ms, 1);
          const e = p < .5 ? 2*p*p : 1 - (-2*p+2)**2/2;
          x = x0 + (tx - x0) * e;
          y = y0 + (ty - y0) * e - Math.sin(p * Math.PI) * arc;
          place();
          p < 1 ? requestAnimationFrame(step) : done();
        };
        requestAnimationFrame(step);
      });
      return true;
    },
    async click() {
      const rip = document.createElement('div');
      rip.id = 'demo-ripple';
      rip.style.left = x + 'px'; rip.style.top = (y + 4) + 'px';
      document.body.append(rip);
      requestAnimationFrame(() => rip.classList.add('go'));
      cur.style.transition = 'scale 90ms';
      cur.style.scale = '.82';
      await new Promise(r => setTimeout(r, 480));
      cur.style.scale = '1';
      setTimeout(() => cur.style.transition = '', 120);
      rip.remove();
    },
    caption(text) {   // 步间不清空:直接换文本,与配音同起止
      cap.textContent = text || '';
      cap.classList.toggle('on', !!text);
    },
  };
})();
"""

# 光标移动过的动作(统一「移过去→涟漪→执行」的镜头语言)
CURSOR_ACTS = {"click", "type", "fill", "hover", "select", "check"}


# 平台设置(open-go-work 设置页写入):headless / voice
PW_CONFIG = Path.home() / ".config" / "open-go-work" / "pw.json"


def browsers_dir() -> Path:
    """Playwright 浏览器缓存:PLAYWRIGHT_BROWSERS_PATH > Linux 默认 ~/.cache/ms-playwright。"""
    explicit = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if explicit and explicit != "0":
        return Path(explicit)
    return Path.home() / ".cache" / "ms-playwright"


def find_chrome() -> str:
    """依次找:playwright 自带 → ms-playwright 缓存 → 系统 chrome。"""
    import glob
    import shutil
    for pat in ("chromium-*/chrome-linux*/chrome",
                "chromium_headless_shell-*/chrome-linux*/headless_shell"):
        hits = sorted(browsers_dir().glob(pat))
        if hits:
            return str(hits[-1])
    for name in ("google-chrome", "chromium", "chromium-browser"):
        if p := shutil.which(name):
            return p
    return ""


def sh(cmd: list[str]) -> str:
    return subprocess.run(cmd, capture_output=True, text=True, check=True).stdout


def dur(path: Path) -> float:
    return float(sh(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                     "-of", "csv=p=0", str(path)]).strip())


async def tts_all(steps: list[dict], voice: str, out: Path) -> list[Path]:
    out.mkdir(parents=True, exist_ok=True)
    files = []
    for i, st in enumerate(steps):
        f = out / f"n{i:02d}.mp3"
        for attempt, v in enumerate((voice, "zh-CN-YunjianNeural")):
            try:
                import edge_tts
                await edge_tts.Communicate(st["say"], v).save(str(f))
                break
            except Exception as e:  # noqa: BLE001
                if attempt:
                    raise
                print(f"[tts] {voice} 失败({e}),换 {v} 重试", file=sys.stderr)
        files.append(f)
    return files


def build_css(theme: dict) -> str:
    accent = theme.get("accent", "#1F2A26")
    bottom = theme.get("caption_bottom", 11)
    size = theme.get("caption_size", 24)
    bg = theme.get("caption_bg", "rgba(24,28,26,.78)")
    css = (INJECT_CSS.replace("%ACCENT%", accent)
           .replace("%C BOTTOM%", f"{bottom}%")   # 占位符不吃单位:必须补 %,否则 bottom 非法被丢、字幕飞出视口
           .replace("%C SIZE%", str(size))
           .replace("%CAP_BG%", bg))
    return css


async def probe(cfg: dict, out: Path) -> None:
    """干跑:不出片不配音,逐步执行并截图,验证选择器与页面节奏。"""
    from playwright.async_api import async_playwright
    out.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as pw:
        import json as _json
        try:
            _w = _json.loads(PW_CONFIG.read_text(encoding="utf-8"))
        except Exception:
            _w = {}
        browser = await pw.chromium.launch(
            executable_path=find_chrome(), args=["--no-sandbox", "--disable-gpu"],
            headless=_w.get("headless", True))
        kw = {"viewport": {"width": cfg.get("width", 1280),
                           "height": cfg.get("height", 720)}}
        if cfg.get("storage_state"):
            kw["storage_state"] = cfg["storage_state"]
        if cfg.get("ignore_https_errors"):
            kw["ignore_https_errors"] = True
        ctx = await browser.new_context(**kw)
        if cfg.get("init_js"):
            await ctx.add_init_script(cfg["init_js"])
        page = await ctx.new_page()
        for i, st in enumerate(cfg["steps"]):
            note = ""
            try:
                await do_step(page, cfg, st, probe_wait=st.get("pause", 1.2))
            except Exception as e:  # noqa: BLE001
                note = f"FAIL: {type(e).__name__} {str(e)[:80]}"
            shot = out / f"probe-{i:02d}.png"
            await page.screenshot(path=str(shot))
            print(f"  步{i} {st.get('action','wait'):7s} {st.get('target','-')[:40]:40s} "
                  f"{note or 'ok'}")
        await browser.close()


async def do_step(page, cfg: dict, st: dict, probe_wait: float | None = None) -> None:
    act = st.get("action", "wait")
    if act in ("load", "goto"):
        url = st.get("url", cfg.get("url", "about:blank"))
        await page.goto(url, wait_until=cfg.get("wait_until", "networkidle"))
        await page.evaluate(INJECT_JS_GLOBAL)
        await page.wait_for_timeout(int((st.get("settle", cfg.get("settle", 0.8))) * 1000))
        return
    if act == "wait":
        await page.wait_for_timeout(int((st.get("pause", 1.0)) * 1000))
        return
    if act == "scroll":
        y = st.get("y", 600)
        await page.mouse.wheel(0, y)
        await page.wait_for_timeout(int((st.get("pause", 1.0)) * 1000))
        return
    if act == "press":
        if st.get("target"):
            await page.locator(st["target"]).first.click(timeout=3000)
        await page.keyboard.press(st.get("key", "Enter"))
        await page.wait_for_timeout(int((st.get("pause", 1.0)) * 1000))
        return
    # 光标系动作:移过去 → 涟漪 → 执行
    sel = st["target"]
    if act in CURSOR_ACTS:
        await page.evaluate("([s, ms]) => window.__demo.move(s, ms)",
                            [sel, st.get("move_ms", 1600)])
    loc = page.locator(sel).first
    await loc.scroll_into_view_if_needed()
    await page.evaluate("() => window.__demo.click()")
    if act == "click":
        await loc.click(timeout=3000)
    elif act in ("type", "fill"):
        await loc.click(timeout=3000)
        await page.wait_for_timeout(250)
        if act == "type":
            await loc.type(st.get("text", ""), delay=st.get("type_delay", 90))
        else:
            await loc.fill(st.get("text", ""))
    elif act == "hover":
        await loc.hover(timeout=3000)
    elif act == "select":
        await loc.select_option(st.get("value", st.get("text", "")), timeout=3000)
    elif act == "check":
        await loc.check(timeout=3000)
    else:
        raise ValueError(f"未知 action: {act}")
    if probe_wait is not None:
        await page.wait_for_timeout(int(probe_wait * 1000))


INJECT_JS_GLOBAL = ""  # goto 后注入(见 run,probe 复用此路径)


async def run(yaml_path: Path, out: Path) -> Path:
    import edge_tts  # noqa: F401
    from playwright.async_api import async_playwright

    cfg = yaml.safe_load(yaml_path.read_text())
    w, h = cfg.get("width", 1280), cfg.get("height", 720)
    import json as _json
    try:
        _w = _json.loads(PW_CONFIG.read_text(encoding="utf-8"))
    except Exception:
        _w = {}
    voice = cfg.get("voice") or _w.get("voice", "zh-CN-YunxiNeural")
    steps = cfg["steps"]
    inject = INJECT_JS.replace("%CSS%", json.dumps(build_css(cfg.get("theme", {}))))

    global INJECT_JS_GLOBAL
    INJECT_JS_GLOBAL = inject

    out.mkdir(parents=True, exist_ok=True)
    audio = await tts_all(steps, voice, out)
    adur = [dur(f) for f in audio]
    sdur = [max(a + 0.45, 2.0) for a in adur]

    async with async_playwright() as pw:
        import json as _json
        try:
            _w = _json.loads(PW_CONFIG.read_text(encoding="utf-8"))
        except Exception:
            _w = {}
        browser = await pw.chromium.launch(
            executable_path=find_chrome(), args=["--no-sandbox", "--disable-gpu"],
            headless=_w.get("headless", True))
        kw = {"viewport": {"width": w, "height": h},
              "record_video_dir": str(out),
              "record_video_size": {"width": w, "height": h}}
        if cfg.get("storage_state"):
            kw["storage_state"] = cfg["storage_state"]  # 已登录会话复用(任意网站)
        if cfg.get("ignore_https_errors"):
            kw["ignore_https_errors"] = True  # 自签/内网证书站点
        ctx = await browser.new_context(**kw)
        if cfg.get("init_js"):
            await ctx.add_init_script(cfg["init_js"])
        await ctx.add_init_script(inject)
        page = await ctx.new_page()
        t0 = time.monotonic()
        marks: list[float] = []

        for i, st in enumerate(steps):
            # 字幕先上(若页面已就绪),再执行动作——配音在动作前 1.6s 内开口
            if st.get("action") in ("load", "goto"):
                await do_step(page, cfg, st)
                await page.evaluate("t => window.__demo.caption(t)", st.get("say", ""))
                marks.append(time.monotonic() - t0)
                spent = 1.0 + st.get("settle", cfg.get("settle", 0.8))
            else:
                await page.evaluate("t => window.__demo.caption(t)", st.get("say", ""))
                marks.append(time.monotonic() - t0)
                await do_step(page, cfg, st)
                spent = 2.6 if st.get("action") in CURSOR_ACTS else 1.0
            remain = sdur[i] - spent + st.get("pause", 0)
            if remain > 0:
                await page.wait_for_timeout(int(remain * 1000))

        video = page.video
        await ctx.close()
        await browser.close()
        raw = await video.path()

    # 音轨按打点拼装:字幕浮现时刻 = 该句音频起点
    seq: list[tuple[str, float]] = []
    prev_end = 0.0
    for i in range(len(audio)):
        start = max(marks[i], prev_end + 0.05)
        if start - prev_end > 0.02:
            seq.append(("sil", start - prev_end))
        seq.append(("aud", float(i)))
        prev_end = start + adur[i]
    parts = []
    for j, (kind, val) in enumerate(seq):
        wv = out / f"s{j:02d}.wav"
        if kind == "sil":
            sh(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi",
                "-i", "anullsrc=r=24000:cl=mono", "-t", f"{val:.3f}", str(wv)])
        else:
            sh(["ffmpeg", "-y", "-loglevel", "error", "-i", str(audio[int(val)]),
                "-ar", "24000", "-ac", "1", str(wv)])
        parts.append(wv.name)
    sh(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi",
        "-i", "anullsrc=r=24000:cl=mono", "-t", "0.6", str(out / "stail.wav")])
    parts.append("stail.wav")
    (out / "alist.txt").write_text("".join(f"file '{w}'\n" for w in parts))
    track = out / "audio.wav"
    sh(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0",
        "-i", str(out / "alist.txt"), "-c:a", "pcm_s16le", str(track)])

    final = out / "final.mp4"
    sh(["ffmpeg", "-y", "-loglevel", "error", "-i", str(raw), "-i", str(track),
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k",
        str(final)])
    return final


def main() -> None:
    ap = argparse.ArgumentParser(description="one-take:一条 yaml 一条过出片")
    ap.add_argument("script", type=Path)
    ap.add_argument("-o", "--out", type=Path, default=Path("/tmp/one-take-out"))
    ap.add_argument("--probe", action="store_true",
                    help="干跑:不配音不录制,逐步截图验证选择器")
    a = ap.parse_args()
    if a.probe:
        cfg = yaml.safe_load(a.script.read_text())
        # probe 不经 run(),这里先备好注入脚本——否则 __demo 从未挂上,click 全炸
        global INJECT_JS_GLOBAL
        INJECT_JS_GLOBAL = INJECT_JS.replace(
            "%CSS%", json.dumps(build_css(cfg.get("theme", {}))))
        asyncio.run(probe(cfg, a.out / "probe"))
        print(f"probe 截图在 {a.out}/probe/,逐张核对后再正式出片")
        return
    final = asyncio.run(run(a.script, a.out))
    print(f"OK {final} ({final.stat().st_size // 1024} KB, {dur(final):.1f}s)")


if __name__ == "__main__":
    main()
