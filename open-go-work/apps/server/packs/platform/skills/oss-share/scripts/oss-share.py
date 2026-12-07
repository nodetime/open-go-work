#!/usr/bin/env python3
# oss-share — 上传文件到阿里云 OSS 私有 bucket,生成带过期时间的签名 URL
# 配置:~/.config/oss-share/env (OSS_ACCESS_KEY_ID / OSS_SECRET_ACCESS_KEY / OSS_BUCKET / OSS_ENDPOINT)
import argparse
import datetime as dt
import mimetypes
import os
import sys
from pathlib import Path

DEFAULT_TTL = 604800  # 7 天


def resolve_config() -> Path:
    """自闭环查找:$OSS_SHARE_ENV → skill 目录内 scripts/.env(本 skill 的一部分)→ ~/.config 全局兜底"""
    import os

    def cfg_dir():
        return Path(os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config"))) / "oss-share"

    if explicit := os.environ.get("OSS_SHARE_ENV"):
        path = Path(explicit)
        if not path.exists():
            sys.exit(f"[oss-share] OSS_SHARE_ENV 指定的 {explicit} 不存在")
        return path
    local = Path(__file__).resolve().parent / ".env"
    if local.exists():
        return local
    for cand in (cfg_dir() / "env", cfg_dir() / ".env"):
        if cand.exists():
            return cand
    sys.exit("[oss-share] 未找到配置。查找顺序:$OSS_SHARE_ENV → skill 内 scripts/.env → ~/.config/oss-share/env"
             "(模板见 scripts/env.example)")

HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
  body {{ font-family: -apple-system, "PingFang SC", "Microsoft YaHei", "Segoe UI", sans-serif;
         max-width: 860px; margin: 2rem auto; padding: 0 1rem; line-height: 1.7; color: #24292f; }}
  h1, h2 {{ border-bottom: 1px solid #d0d7de; padding-bottom: .3em; }}
  pre {{ background: #f6f8fa; padding: 1em; border-radius: 6px; overflow-x: auto; font-size: 0.9em; }}
  code {{ background: #f6f8fa; padding: .2em .4em; border-radius: 3px; font-size: 0.9em; }}
  pre code {{ padding: 0; background: none; }}
  table {{ border-collapse: collapse; }} th, td {{ border: 1px solid #d0d7de; padding: 6px 12px; }}
  th {{ background: #f6f8fa; }}
  blockquote {{ border-left: 4px solid #d0d7de; margin: 0; padding: 0 1em; color: #57606a; }}
  img {{ max-width: 100%; }}
  footer {{ margin-top: 3rem; font-size: .8em; color: #8b949e; border-top: 1px solid #d0d7de; padding-top: .5em; }}
  @page {{ margin: 1.2cm; }}
</style>
</head>
<body>
{body}
<footer>由 oss-share 生成 · {date}</footer>
</body>
</html>
"""


def load_config():
    CONFIG_PATH = resolve_config()
    try:
        import oss2  # 延迟导入,--help 不需要依赖
    except ImportError:
        sys.exit("[oss-share] 缺少核心依赖 oss2。平台内置形态:在 apps/server 执行 uv sync;单独使用:pip install oss2"
                 "(详见 skill SKILL.md「运行环境与依赖」)")

    values = {}
    for line in CONFIG_PATH.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            values[k.strip()] = v.strip()
    missing = [k for k in ("OSS_ACCESS_KEY_ID", "OSS_SECRET_ACCESS_KEY", "OSS_BUCKET", "OSS_ENDPOINT")
               if not values.get(k)]
    if missing:
        sys.exit(f"[oss-share] 配置缺失: {', '.join(missing)}(检查 {CONFIG_PATH})")
    if not values["OSS_ENDPOINT"].startswith("http"):
        values["OSS_ENDPOINT"] = "https://" + values["OSS_ENDPOINT"]
    return values, oss2


def get_bucket():
    cfg, oss2 = load_config()
    auth = oss2.Auth(cfg["OSS_ACCESS_KEY_ID"], cfg["OSS_SECRET_ACCESS_KEY"])
    return oss2.Bucket(auth, cfg["OSS_ENDPOINT"], cfg["OSS_BUCKET"]), cfg


def get_public_bucket():
    """签名 URL 必须基于公网 endpoint:上传可走内网省流量,URL 自动转公网。"""
    cfg, oss2 = load_config()
    auth = oss2.Auth(cfg["OSS_ACCESS_KEY_ID"], cfg["OSS_SECRET_ACCESS_KEY"])
    pub = cfg.get("OSS_PUBLIC_ENDPOINT") or cfg["OSS_ENDPOINT"].replace("-internal", "")
    return oss2.Bucket(auth, pub, cfg["OSS_BUCKET"])


def make_key(filename: str) -> str:
    date = dt.date.today().strftime("%Y%m%d")
    return f"share/{date}/{filename}"


def normalize_key(obj: str) -> str:
    obj = obj.strip().strip("/")
    if not obj.startswith("share/"):
        obj = f"share/{obj}"
    return obj


def public_host(cfg) -> str:
    ep = cfg.get("OSS_PUBLIC_ENDPOINT") or cfg["OSS_ENDPOINT"].replace("-internal", "")
    return ep.replace("https://", "").replace("http://", "")


def ensure_exists(bucket, key):
    import oss2
    try:
        bucket.head_object(key)
    except oss2.exceptions.NoSuchKey:
        sys.exit(f"[oss-share] 对象不存在: {key}(用 oss-share ls 查看)")


def guess_type(path: str) -> str:
    ctype, _ = mimetypes.guess_type(path)
    if ctype is None:
        ctype = "application/octet-stream"
    return ctype + "; charset=utf-8" if ctype.startswith("text/") else ctype


def render_markdown(path: Path) -> bytes:
    try:
        import markdown
    except ImportError:
        sys.exit("[oss-share] --render 缺少依赖 markdown。平台内置形态:在 apps/server 执行 uv sync;单独使用:pip install markdown")
    body = markdown.markdown(
        path.read_text(encoding="utf-8"),
        extensions=["tables", "fenced_code", "toc", "sane_lists"],
    )
    html = HTML_TEMPLATE.format(title=path.stem, body=body, date=dt.date.today().isoformat())
    return html.encode("utf-8")


def html_to_pdf(html_text: str) -> bytes:
    """OSS 默认域名对网页类文件强制下载(防钓鱼),PDF 不受限、浏览器原生预览——--pdf 走此路径。"""
    try:
        from weasyprint import HTML
    except ImportError:
        sys.exit("[oss-share] --pdf 需要 weasyprint(平台未内置,含系统库):pip install weasyprint")
    return HTML(string=html_text).write_pdf()


def cmd_pub(args):
    bucket, cfg = get_bucket()
    path = Path(args.file).expanduser().resolve()
    if not path.is_file():
        sys.exit(f"[oss-share] 文件不存在: {path}")

    is_md = path.suffix.lower() in (".md", ".markdown")
    is_html = path.suffix.lower() in (".html", ".htm")
    # 小文件 / 渲染 / PDF 走内存 bytes;>100MB 直传走分片流式,不整读入内存(put_object 整读 200MB 实测峰值 251MB)
    in_memory = args.pdf or (is_md and args.render) or path.stat().st_size <= 100 * 1024 * 1024

    if args.pdf and not (is_md or is_html):
        sys.exit("[oss-share] --pdf 仅支持 md / html 输入")

    if args.pdf:
        html_text = render_markdown(path).decode("utf-8") if is_md else path.read_text(encoding="utf-8")
        data, name, ctype = html_to_pdf(html_text), path.stem + ".pdf", "application/pdf"
    elif is_md and args.render:
        # key 不带 .html 后缀:OSS 默认域名对 .html/.htm 后缀的对象强制下载(浏览器按 Content-Type 渲染,无需后缀)
        data, name, ctype = render_markdown(path), path.stem, "text/html; charset=utf-8"
    elif in_memory:
        data, name, ctype = path.read_bytes(), path.name, guess_type(str(path))
        if is_html:
            name = path.stem  # 同上,去后缀以获得点击即预览
    else:
        data, name, ctype = None, path.stem if is_html else path.name, guess_type(str(path))

    key = make_key(args.name or name)
    if in_memory:
        bucket.put_object(key, data, headers={"Content-Type": ctype})
        data_len = len(data)
    else:
        import oss2
        oss2.resumable_upload(bucket, key, str(path), headers={"Content-Type": ctype})
        data_len = path.stat().st_size

    if args.forever:
        bucket.put_object_acl(key, "public-read")
        print(f"[oss-share] 已上传并设为永久公开: {key} ({data_len} bytes)")
        print(f"https://{cfg['OSS_BUCKET']}.{public_host(cfg)}/{key}")
        return

    url = get_public_bucket().sign_url("GET", key, args.ttl, slash_safe=True)
    expire = dt.datetime.now() + dt.timedelta(seconds=args.ttl)
    print(f"[oss-share] 已上传: {key} ({data_len} bytes)")
    print(f"[oss-share] 签名 URL(有效期至 {expire:%Y-%m-%d %H:%M}):")
    print(url)


def cmd_ls(args):
    import oss2
    bucket, _ = get_bucket()
    prefix = args.prefix or "share/"
    found = False
    for obj in oss2.ObjectIterator(bucket, prefix=prefix):
        found = True
        modified = dt.datetime.fromtimestamp(obj.last_modified).strftime("%Y-%m-%d %H:%M")
        try:
            acl = bucket.get_object_acl(obj.key).acl
            mark = "  [永久]" if acl == "public-read" else ""
        except Exception:
            mark = ""
        print(f"{modified}  {obj.key}  ({obj.size} B){mark}")
    if not found:
        print(f"(前缀 {prefix} 下没有对象)")


def cmd_rm(args):
    bucket, _ = get_bucket()
    key = normalize_key(args.object)
    bucket.delete_object(key)
    print(f"[oss-share] 已删除: {key}")


def cmd_url(args):
    bucket, _ = get_bucket()
    key = normalize_key(args.object)
    ensure_exists(bucket, key)
    url = get_public_bucket().sign_url("GET", key, args.ttl, slash_safe=True)
    expire = dt.datetime.now() + dt.timedelta(seconds=args.ttl)
    print(f"[oss-share] {key} 签名 URL(有效期至 {expire:%Y-%m-%d %H:%M}):")
    print(url)


def cmd_forever(args):
    bucket, cfg = get_bucket()
    key = normalize_key(args.object)
    ensure_exists(bucket, key)
    bucket.put_object_acl(key, "public-read")
    print(f"[oss-share] 已设为永久公开(互联网任何人可访问): {key}")
    print(f"https://{cfg['OSS_BUCKET']}.{public_host(cfg)}/{key}")


def cmd_private(args):
    bucket, _ = get_bucket()
    key = normalize_key(args.object)
    ensure_exists(bucket, key)
    bucket.put_object_acl(key, "private")
    print(f"[oss-share] 已转回私有,公开链接即刻失效;需要时用 url 命令重新生成签名链接: {key}")


def cmd_check(args):
    import oss2
    bucket, cfg = get_bucket()
    try:
        info = bucket.get_bucket_info()
    except oss2.exceptions.NoSuchBucket:
        sys.exit(f"[oss-share] bucket {cfg['OSS_BUCKET']} 不存在(检查 OSS_ENDPOINT 地域是否一致)")
    except oss2.exceptions.ServerError as e:
        sys.exit(f"[oss-share] 认证/网络失败: {e.status} {e.message}")
    print(f"[oss-share] 连通 OK — bucket: {info.name}")
    print(f"  地域: {info.location}  创建: {info.creation_date}")
    acl = getattr(getattr(info, "acl", None), "grant", None) or str(getattr(info, "acl", "unknown"))
    print(f"  权限: {acl}  (应为 private)")


def main():
    p = argparse.ArgumentParser(prog="oss-share", description="上传文件到 OSS 私有 bucket 并生成签名 URL")
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("pub", help="上传并生成签名 URL")
    sp.add_argument("file", help="本地文件路径")
    sp.add_argument("--ttl", type=int, default=DEFAULT_TTL, help="链接有效期(秒),默认 604800(7天)")
    sp.add_argument("--render", action="store_true", help="markdown 先渲染为 HTML 再上传")
    sp.add_argument("--pdf", action="store_true", help="md/html 转为 PDF 上传(浏览器在线预览,不受 OSS 默认域名强制下载限制)")
    sp.add_argument("--forever", action="store_true", help="上传后设为永久公开(无签名直接访问)")
    sp.add_argument("--name", help="自定义对象名(不含 share/日期前缀)")
    sp.set_defaults(func=cmd_pub)

    sp = sub.add_parser("url", help="对已有对象生成/续期签名 URL(不重新上传)")
    sp.add_argument("object", help="对象名(ls 可查)")
    sp.add_argument("--ttl", type=int, default=DEFAULT_TTL, help="有效期(秒),默认 604800(7天)")
    sp.set_defaults(func=cmd_url)

    sp = sub.add_parser("forever", help="转为永久公开(对象公共读)")
    sp.add_argument("object", help="对象名(ls 可查)")
    sp.set_defaults(func=cmd_forever)

    sp = sub.add_parser("private", help="撤销永久公开,转回私有")
    sp.add_argument("object", help="对象名(ls 可查)")
    sp.set_defaults(func=cmd_private)

    sp = sub.add_parser("ls", help="列出已分享对象")
    sp.add_argument("--prefix", default="share/", help="对象前缀,默认 share/")
    sp.set_defaults(func=cmd_ls)

    sp = sub.add_parser("rm", help="删除对象")
    sp.add_argument("object", help="对象名(或 share/ 开头完整名)")
    sp.set_defaults(func=cmd_rm)

    sp = sub.add_parser("check", help="验证配置与连通性")
    sp.set_defaults(func=cmd_check)

    args = p.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
