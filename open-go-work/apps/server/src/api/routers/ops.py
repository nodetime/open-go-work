"""系统运维域路由:定时任务 / CC 运行时版本 / OSS 能力 / 系统运维(设置页)。

12-05 routes.py 拆分第二刀:尾部四节整体迁出,行为零变化;
共享符号 _admin 单向引自 api/auth;由主路由 include(测试零改动)。
"""
import asyncio
import shlex
import shutil
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request

from api.auth import require_admin as _admin  # 薄代理同源(api/routes._admin 的本体)
from api.schemas import (
    CCInstallIn,
    CCVersionStatus,
    CredCreateIn,
    CredProbeIn,
    CronCreateIn,
    CronJobItem,
    CronRunItem,
    CronToggleIn,
    CronUpdateIn,
    OssConfigIn,
    PwHeadlessIn,
    PwInstallIn,
    PwUninstallIn,
    ScriptItem,
    SystemDoctorItem,
    SystemDoctorOut,
    SystemRestartIn,
)
from api.state import state  # 类型化服务定位器(12-05)
from application.cc_version_service import CCVersionService
from application.ports import ScriptRunner
from application.schedule_service import ScheduleService
from domain.timeutil import now_utc, to_display

router = APIRouter()


# ---------------------------------------------------------------- 定时任务
@router.get("/api/schedule", response_model=list[CronJobItem])
async def schedule_list(request: Request) -> list[CronJobItem]:
    """任务列表:cron 人话 + 上次/下次运行,前端定时页直读。"""
    _admin(request)
    svc: ScheduleService = state(request).schedule
    return [CronJobItem(**j) for j in svc.list_jobs()]


@router.post("/api/schedule", response_model=CronJobItem)
async def schedule_create(request: Request, body: CronCreateIn) -> CronJobItem:
    """新建任务:五段 cron 校验,入库即装载,下次运行立刻可见。

    kind=script 时 prompt 为受控脚本名(登记期即校验存在),
    执行零模型开销——运维类周期活不为确定性步骤花 token。
    """
    _admin(request)
    svc: ScheduleService = state(request).schedule
    try:
        j = svc.create(
            body.name.strip(), body.cron.strip(), body.prompt.strip(),
            body.packs, kind=body.kind, project_id=body.project_id,
        )
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    return CronJobItem(**j)


@router.put("/api/schedule/{job_id}", response_model=CronJobItem)
async def schedule_update(request: Request, job_id: int, body: CronUpdateIn) -> CronJobItem:
    """编辑任务(prompt 二次修改/改名/改 cron/换包换类型)。

    校验同新建;改完重装调度器,下次运行按新 cron 即时刷新。
    启停与执行历史不受影响。
    """
    _admin(request)
    svc: ScheduleService = state(request).schedule
    try:
        j = svc.update(
            job_id, body.name.strip(), body.cron.strip(), body.prompt.strip(),
            body.packs, kind=body.kind, project_id=body.project_id,
        )
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    if j is None:
        raise HTTPException(404, "任务不存在")
    return CronJobItem(**j)


@router.get("/api/schedule/scripts", response_model=list[ScriptItem])
async def schedule_scripts(request: Request) -> list[ScriptItem]:
    """可绑定的受控脚本清单:控制台登记脚本任务时的下拉源。"""
    _admin(request)
    runner: ScriptRunner = state(request).scripts
    return [ScriptItem(**s) for s in runner.list()]


# ---------------------------------------------------------------- CC 运行时版本
# ---------------------------------------------------------------- OSS 能力
@router.get("/api/oss/status")
async def oss_status(request: Request) -> dict:
    """检测:依赖(CLI)/配置(掩码)/上次测通路结果。"""
    _admin(request)
    return state(request).oss.status()


@router.post("/api/oss/config")
async def oss_config(request: Request, body: OssConfigIn) -> dict:
    """保存配置:写入托管 env(600 权限);AK/SK 只进不回。"""
    _admin(request)
    try:
        state(request).oss.save(
            body.access_key_id.strip(), body.secret.strip(),
            body.bucket.strip(), body.endpoint.strip(),
        )
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    return {"ok": True, "msg": "已保存,建议立即测试通路"}


@router.post("/api/oss/install")
async def oss_install(request: Request) -> dict:
    """核对 oss-share 依赖:oss2/markdown 是项目依赖(uv sync)、脚本随仓库,缺了给处理指引。"""
    _admin(request)
    ok, msg = state(request).oss.install()
    if not ok:
        raise HTTPException(409, msg)
    return {"ok": True, "msg": msg}


@router.post("/api/oss/test")
async def oss_test(request: Request) -> dict:
    """测通路:check 连通 + 上传探针文件,返回可点开的测试链接。"""
    _admin(request)
    return await state(request).oss.test()


# ---------------------------------------------------------------- CC 运行时版本
_CRED_LABELS = {
    "zhihu_zc0": "知乎登录态(z_c0)",
    "zhipu_key": "智谱 API key",
    "oss_ak": "阿里 OSS AK",
    "oss_secret": "阿里 OSS Secret",
}


@router.get("/api/skills/backup")
async def skill_backup_status(request: Request) -> dict:
    """上次备份记录 + 包内 manifest(详情口数据源);空=从未备份。"""
    _admin(request)
    rec = state(request).skill_last()
    rec.setdefault("manifest", state(request).skill_manifest())
    return rec


@router.post("/api/skills/backup")
async def skill_backup_run(request: Request) -> dict:
    """一键备份闭环:打包(排除 .env/__pycache__)→ OSS 私有对象(180 天)→ 记录。"""
    _admin(request)
    try:
        rec = await state(request).skill_backup()
    except Exception as e:
        raise HTTPException(502, f"备份失败:{e}") from e
    return {"ok": True, **rec}


@router.post("/api/skills/restore-plan")
async def skill_restore_plan(request: Request) -> dict:
    """拉最新备份并与本地逐文件比对:backup_only/differs/same/local_only。"""
    _admin(request)
    archive = None
    try:
        archive = await state(request).skill_fetch()
        plan = state(request).skill_plan(archive)
    except Exception as e:
        raise HTTPException(502, f"比对失败:{e}") from e
    finally:
        # 12-05 审计修复:restore 下载目录零清理——比对/恢复完连目录清掉
        if archive is not None:
            shutil.rmtree(archive.parent, ignore_errors=True)
    return plan


@router.post("/api/skills/restore")
async def skill_restore(request: Request, body: dict) -> dict:
    """只恢复勾选项;被覆盖的本地原件先快照(restore-snapshots/<ts>/)。"""
    _admin(request)
    paths = body.get("paths") or []
    if not paths:
        raise HTTPException(400, "未选择要恢复的文件")
    archive = None
    try:
        archive = await state(request).skill_fetch()
        done = state(request).skill_restore(archive, paths)
    except Exception as e:
        raise HTTPException(502, f"恢复失败:{e}") from e
    finally:
        if archive is not None:
            shutil.rmtree(archive.parent, ignore_errors=True)
    return {"ok": True, "restored": done}


@router.get("/api/vitals")
async def vitals(request: Request) -> dict:
    """命脉灯(ADR-005):微信(进)/OSS(出);OSS 探针带 TTL 缓存防轮询打爆。"""
    _admin(request)
    wechat = state(request).bridge.status().get("state", "offline")
    return await state(request).vitals.snapshot_async(wechat)


# ---------------------------------------------------------------- 系统运维(设置页)
_RESTART_DELAY_SEC = 45


def _app_restart_argv(st, unit: str) -> list[str]:
    """「重启服务」命令(策略二选一,均为延迟 + 与应用进程脱离——自杀式重启
    会把处理请求的进程杀在半路,响应回不去):

    - restart_cmd 非空(非 systemd 托管,如本地 ./ogw):setsid 新会话后台跑,
      托管方按进程组收应用时不会连带收掉重启器
    - 否则 systemd-run 独立 unit 延迟 restart(线上形态,行为不变)
    """
    delayed = f"sleep {_RESTART_DELAY_SEC} && "
    if st.restart_cmd.strip():
        inner = shlex.quote(delayed + st.restart_cmd.strip())
        return ["/bin/bash", "-c", f"setsid nohup /bin/bash -c {inner} >/dev/null 2>&1 &"]
    return ["systemd-run", "--user", "--collect", f"--unit={unit}", "/bin/bash", "-c",
            delayed + f"systemctl --user restart {shlex.quote(st.systemd_unit)}"]


def _sysops(request: Request):
    """运维命令执行口(可注入:测试替身替换;生产 subprocess,限时)。"""
    runner = getattr(request.app.state, "sysops_runner", None)
    if runner is not None:
        return runner
    import subprocess as _sp

    def _run(argv: list[str]) -> int:
        r = _sp.run(argv, capture_output=True, text=True, check=False, timeout=30)
        return r.returncode

    return _run


@router.get("/api/system/doctor", response_model=SystemDoctorOut)
async def system_doctor(request: Request) -> SystemDoctorOut:
    """一键体检(只读零副作用):能答这条的就是「服务自身 ✅」,其余逐项现查。

    覆盖:数据/依赖(node、claude)/网关容器与端口/微信通道/CC 池/磁盘内存。
    每项都给 ok + 一句人话,设置页直接渲染;单项失败不炸整体(体检的意义
    就是在坏的时候还能说出哪坏了)。
    """
    _admin(request)
    import shutil as _shutil
    import subprocess as _sp

    items: list[SystemDoctorItem] = []
    st = state(request).settings

    def add(name: str, ok: bool, detail: str = "") -> None:
        items.append(SystemDoctorItem(name=name, ok=ok, detail=detail))

    add("服务自身", True, f"{st.port if hasattr(st, 'port') else 8300} 端口在答")
    db = Path(st.db_path).parent / "open-go-work.db" if hasattr(st, "db_path") else None
    add("数据目录", bool(db and db.exists()),
        str(db.parent.name) if db and db.exists() else "库文件未找到")
    for name, tool in (("node", "node"), ("claude CLI", "claude")):
        w = _shutil.which(tool)
        if not w and tool == "node":
            w = str(Path.home() / ".nvm/versions/node")
            w = w if Path(w).exists() else None
        add(name, bool(w), w or "未找到")
    # 网关:容器状态 + 存活探针
    try:
        r = _sp.run(["docker", "inspect", "-f", "{{.State.Status}}", st.gateway_container],
                    capture_output=True, text=True, check=False, timeout=15)
        gw_state = r.stdout.strip()
    except Exception:
        gw_state = ""
    add("网关容器", gw_state == "running", gw_state or "docker 不可用")
    # 探针地址取网关实际配置(external=OGW_GATEWAY_URL / local=本地端口),不写死端口
    gateway = getattr(request.app.state, "gateway", None)
    gw_base = (gateway.base_url() if gateway is not None
               else f"http://127.0.0.1:{st.gateway_port}").rstrip("/")
    try:
        import urllib.request as _u

        probe = _u.urlopen(f"{gw_base}/health/liveliness", timeout=5)
        add("网关探针", probe.status == 200, f"{gw_base} liveliness 200")
    except Exception as e:
        add("网关探针", False, f"{gw_base} 不可达:{type(e).__name__}")
    bridge = getattr(request.app.state, "bridge", None)
    st_b = bridge.status().get("state", "?") if bridge else "?"
    add("微信通道", st_b == "running", f"状态 {st_b}")
    pool = getattr(request.app.state, "claude", None)
    n_pool = len(getattr(pool, "_pool", {}) or {}) if pool else 0
    add("CC 池", pool is not None, f"{n_pool} 个活会话")
    try:
        du = _shutil.disk_usage(str(Path.home()))
        add("磁盘", du.free > 5 * 1024**3, f"剩余 {du.free // 1024**3} GB")
    except Exception:
        add("磁盘", False, "读不到")
    return SystemDoctorOut(
        items=items, checked_at=to_display(now_utc(), "%Y-%m-%d %H:%M:%S") or "")


@router.post("/api/system/restart")
async def system_restart(request: Request, body: SystemRestartIn) -> dict:
    """一键重启(设置页)。红线:app 绝不直接 systemctl restart 自己——
    处理请求的进程会被杀在半路,响应都回不去(发版同款教训),必须
    systemd-run 独立 unit + 延迟;gateway 是 docker restart,不自杀,直跑。

    有在途任务时 app 重启默认 409(force 放行);gateway 重启会断模型
    请求,与 app 同提示。"""
    _admin(request)
    run = _sysops(request)
    targets = [t for t in body.targets if t in ("app", "gateway")]
    out: dict = {}
    if "app" in targets:
        lanes = getattr(request.app.state, "im_lanes", None)
        running = [r for r in (lanes.snapshot() if lanes else []) if r.get("running")]
        if running and not body.force:
            raise HTTPException(
                409, f"有 {len(running)} 个任务在跑,确认打断请加 force")
        import time as _t

        unit = f"ogw-restart-{int(_t.time())}"
        rc = run(_app_restart_argv(state(request).settings, unit))
        out["app"] = {"scheduled": rc == 0, "delayed": True,
                      "delay_sec": _RESTART_DELAY_SEC, "unit": unit}
    if "gateway" in targets:
        rc = run(["docker", "restart", state(request).settings.gateway_container])
        out["gateway"] = {"restarted": rc == 0}
    if not out:
        raise HTTPException(422, "targets 里没有可识别的目标(app/gateway)")
    return {"ok": True, **out}


@router.get("/api/creds")
async def creds_status(request: Request) -> dict:
    """凭证配置中心:三件凭证的掩码与状态(ADR-005 配置时层;值永不回传)。"""
    _admin(request)
    cs = state(request).creds  # 组装根代持(架构红线:api 不碰 infrastructure)
    out = []
    for name, label in _CRED_LABELS.items():
        if name == "oss_secret":
            continue  # secret 跟随 AK 生命周期,不单列
        out.append({"name": name, "label": label, "custom": False,
                    "masked": cs.mask(cs.read_credential(name))})
    for item in cs.list_custom():  # 用户手动新建的,排在内置之后
        out.append({"name": item["name"], "label": item["label"], "custom": True,
                    "env_key": item["env_key"], "probe": item["probe"],
                    "masked": cs.mask(cs.read_credential(item["name"]))})
    return {"creds": out}


@router.post("/api/creds")
async def cred_create(request: Request, body: CredCreateIn) -> dict:
    """手动新建凭证:名称 + 环境变量名(可空,空则系统生成 CRED_xxx)+ 值。值只进不出。"""
    _admin(request)
    try:
        name = state(request).creds.create_custom(
            body.label, body.env_key, body.value,
            probe=body.probe.model_dump() if body.probe else None)
    except FileExistsError as e:
        raise HTTPException(409, str(e)) from e
    except ValueError as e:  # 含 ProbeConfigError(ValueError 子类):消息可直接给用户看
        raise HTTPException(422, str(e)) from e
    return {"ok": True, "name": name, "msg": "已创建"}


@router.put("/api/creds/{name}/probe")
async def cred_set_probe(request: Request, name: str, body: CredProbeIn) -> dict:
    """设置/清除自定义凭证的测活配置(probe=null 清除)。内置凭证有专属探针,不可改。"""
    _admin(request)
    try:
        found = state(request).creds.set_custom_probe(
            name, body.probe.model_dump() if body.probe else None)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    if not found:
        raise HTTPException(404, "凭证不存在或不是自定义凭证")
    return {"ok": True}


@router.delete("/api/creds/{name}")
async def cred_delete(request: Request, name: str) -> dict:
    """删除手动新建的凭证。内置凭证(知乎/智谱/OSS)只能更换,不在此删除。"""
    _admin(request)
    if not state(request).creds.delete_custom(name):
        raise HTTPException(404, "凭证不存在或不可删除(内置凭证只能更换)")
    return {"ok": True}


@router.post("/api/creds/{name}")
async def cred_write(request: Request, name: str, body: dict) -> dict:
    """写凭证(空值=清除)。zhipu 同步 server .env(重启生效);oss 成对后透写 oss-share。"""
    _admin(request)
    cs = state(request).creds
    try:
        cs.write_credential(name, str(body.get("value", "")))
    except KeyError as e:
        raise HTTPException(404, str(e)) from e
    note = "已保存" + (
        ";已同步 server .env,重启服务后注入 CC 子进程" if name == "zhipu_key" else "")
    return {"ok": True, "msg": note}


@router.post("/api/creds/{name}/test")
async def cred_test(request: Request, name: str) -> dict:
    """测活:ok 绿 / invalid 红 / blocked 黄(网络风控受限,凭证未必坏)。"""
    _admin(request)
    return await state(request).cred_probe(name)


@router.get("/api/pw/status")
async def pw_status(request: Request) -> dict:
    """Playwright 运行时全景:库版本/可用版本/已装浏览器/headless 约定/busy。"""
    _admin(request)
    return await asyncio.to_thread(state(request).pw.status)  # P1-1:子进程查询离循环


@router.post("/api/pw/install")
async def pw_install(request: Request, body: PwInstallIn) -> dict:
    """装/升级:kind=lib(pip 用户级,version 空=最新)或 browser(下载到缓存)。"""
    _admin(request)
    svc = state(request).pw
    if body.kind == "lib":
        ok, msg = svc.install_lib(body.version.strip())
    elif body.kind == "browser":
        ok, msg = svc.install_browser(body.browser.strip(), body.with_deps)
    else:
        raise HTTPException(400, "kind 只认 lib/browser")
    if not ok:
        raise HTTPException(409, msg)
    return {"ok": True, "msg": f"已启动:{msg};进度看 /api/pw/status 的 last"}


@router.get("/api/pw/stale")
async def pw_stale(request: Request) -> dict:
    """升级残留(已装但当前库不再引用的 chromium revision)。"""
    _admin(request)
    return {"stale": await asyncio.to_thread(state(request).pw.stale)}  # P1-1


@router.post("/api/pw/clean-stale")
async def pw_clean_stale(request: Request) -> dict:
    """一键清理升级残留(当前引用的绝不动)。"""
    _admin(request)
    n, detail = state(request).pw.clean_stale()
    return {"ok": True, "removed": n, "detail": detail}


@router.post("/api/pw/uninstall")
async def pw_uninstall(request: Request, body: PwUninstallIn) -> dict:
    """删浏览器缓存目录(name-revision);库不提供卸载(pip 环境共用)。"""
    _admin(request)
    ok, _msg = state(request).pw.uninstall_browser(body.name.strip(), body.revision.strip())
    if not ok:
        raise HTTPException(404, "缓存目录不存在")
    return {"ok": True}


@router.post("/api/pw/install-deps")
async def pw_install_deps(request: Request, body: dict) -> dict:
    """补齐 one-take 技能依赖:pip 类装用户级(缺 pip 先免 sudo 自举);
    系统类按平台包管理器装(brew/apt-get/dnf,非 root 走 sudo -n),装不了回手动命令。"""
    _admin(request)
    ok, msg = state(request).pw.install_deps(body.get("names") or [])
    if not ok:
        raise HTTPException(409, msg)
    return {"ok": True, "msg": f"已启动:{msg};进度看 /api/pw/status 的 last"}


@router.post("/api/pw/headless")
async def pw_headless(request: Request, body: PwHeadlessIn) -> dict:
    """有头/无头约定(写 ~/.config/open-go-work/pw.json,技能脚本读取)。"""
    _admin(request)
    state(request).pw.set_headless(body.headless)
    return {"ok": True, "headless": body.headless}


@router.get("/api/cc/version", response_model=CCVersionStatus)
async def cc_version_status(request: Request) -> CCVersionStatus:
    """当前/最新/操作状态;探测失败的字段为空串(不炸状态端点)。"""
    _admin(request)
    svc: CCVersionService = state(request).cc_version
    return CCVersionStatus(**await asyncio.to_thread(svc.status))  # P1-1:npm view 最坏 300s


@router.get("/api/cc/changelog-interpret")
async def cc_changelog_interpret(request: Request, version: str) -> dict:
    """版本更新解读:GitHub 原文 + 网关 LLM 中文摘要(结构化三段)。

    网关不可用/解读失败 → 只回原文(raw),前端照常可看(降级不废)。
    """
    _admin(request)
    ch = getattr(request.app.state, "cc_changelog", None)
    if ch is None:
        raise HTTPException(503, "changelog 模块未注入")
    try:
        md = await asyncio.to_thread(ch.fetch_changelog)
    except Exception as e:
        raise HTTPException(502, f"CHANGELOG 拉取失败: {e}") from e
    section = ch.extract_section(md, version)
    if not section:
        raise HTTPException(404, f"changelog 无版本 {version} 段")
    gw = state(request).gateway
    # 模型名兜底(2026-12-11 实报 401):settings.claude_model 读
    # OGW_CLAUDE_MODEL,旧 .env 只有裸 CLAUDE_MODEL(读不到的旧键)→
    # 空模型名发网关被 litellm 回 401。空则用模型表默认 alias。
    _models = getattr(state(request), "models", None)
    model = state(request).settings.claude_model or next(
        (e.alias for e in _models.list_all() if e.enabled and e.is_default),
        "") if _models is not None else state(request).settings.claude_model
    report, error = "", ""
    if gw.state() == "running":  # 12-05 审计修复:原为绑定方法与串比较恒 False
        try:
            report = await asyncio.to_thread(
                ch.interpret, section,
                base_url=gw.base_url(), api_key=gw.api_key,
                model=model)
        except Exception as e:
            error = str(e)[:200]
    else:
        # 网关懒启动未开 → 直连默认模型(Anthropic 兼容,与 CC 直连同款)
        entry = next((e for e in state(request).models.list_all()
                      if e.enabled and e.api_key
                      and (e.is_default or not e.is_vision)), None)
        if entry is None:
            error = "模型网关未运行且无可直连模型"
        else:
            try:
                report = await asyncio.to_thread(
                    ch.interpret_direct, section,
                    base_url=entry.base_url, api_key=entry.api_key,
                    model=entry.litellm_model)
            except Exception as e:
                error = f"直连解读失败: {str(e)[:160]}"
    if not report and not error:
        # 空正文不静默:截断/模型异常时用户要看到原因,而非空白报告
        error = "模型未返回正文(输出疑似被截断,可稍后重试)"
    return {"version": version, "raw": section, "report": report,
            "error": error}


@router.get("/api/cc/versions")
async def cc_version_list(request: Request) -> dict:
    """可安装的版本(新 → 旧,近 30 个):升级/回退下拉源。"""
    _admin(request)
    svc: CCVersionService = state(request).cc_version
    return {"versions": await asyncio.to_thread(svc.versions)}  # P1-1


@router.post("/api/cc/install")
async def cc_install(request: Request, body: CCInstallIn) -> dict:
    """后台安装指定版本(空=最新):装→验→败则自动回退;busy 拒并发。"""
    _admin(request)
    svc: CCVersionService = state(request).cc_version
    ok, code, msg = svc.install(body.version)
    if not ok:
        raise HTTPException(409 if code == "busy" else 422, msg)
    return {"ok": True, "msg": f"开始安装 {msg},状态轮询 /api/cc/version"}


@router.post("/api/schedule/{job_id}/toggle", response_model=CronJobItem)
async def schedule_toggle(request: Request, job_id: int, body: CronToggleIn) -> CronJobItem:
    """启停:停=从调度器卸载(库留档),启=重装。"""
    _admin(request)
    svc: ScheduleService = state(request).schedule
    j = svc.set_enabled(job_id, body.enabled)
    if j is None:
        raise HTTPException(404, f"任务 {job_id} 不存在")
    return CronJobItem(**j)


@router.post("/api/schedule/{job_id}/run")
async def schedule_run_now(request: Request, job_id: int) -> dict:
    """立即执行一次(后台跑,历史照落):给「装好了先试试」一个按钮。"""
    _admin(request)
    svc: ScheduleService = state(request).schedule
    if not svc.trigger(job_id):
        raise HTTPException(404, f"任务 {job_id} 不存在")
    return {"ok": True, "msg": "已触发,结果看执行历史"}


@router.delete("/api/schedule/{job_id}")
async def schedule_delete(request: Request, job_id: int) -> dict:
    """删除任务及其执行历史(不可逆)。"""
    _admin(request)
    svc: ScheduleService = state(request).schedule
    if not svc.delete(job_id):
        raise HTTPException(404, f"任务 {job_id} 不存在")
    return {"ok": True}


@router.get("/api/schedule/{job_id}/runs", response_model=list[CronRunItem])
async def schedule_runs(request: Request, job_id: int) -> list[CronRunItem]:
    """执行历史:最近 N 次,含产出摘要与失败原因。"""
    _admin(request)
    svc: ScheduleService = state(request).schedule
    if svc.get(job_id) is None:
        raise HTTPException(404, f"任务 {job_id} 不存在")
    return [
        CronRunItem(
            id=r.id, job_id=r.job_id, status=r.status, started_at=r.started_at,
            finished_at=r.finished_at, output=r.output, error=r.error,
        )
        for r in svc.runs(job_id)
        if r.id is not None
    ]


# 站点与端口登记路由已迁 site 域(modules/site/api/routes.py;2026-11-23 域抽取)
