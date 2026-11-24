"""附件 OSS 镜像(ADR-009):本地落盘后的异步双写 + 预览回源代理。

key 派生(D5,路径确定性):attach/{tag}/{相对根的路径}
  - 微信附件:tag=wx,根=upload_root
  - web 项目附件:tag=项目目录名(pN),根=项目 cwd
镜像尽力而为:失败 warning 不重试不阻塞;凭证未配置时静默禁用(不炸主链)。
生命周期 attach/ 30 天:首次使用幂等创建(同 id 规则覆盖)。
预览回源走服务端代理(同地域内网,浏览器全程同源无 CORS)。
"""
from __future__ import annotations

import asyncio
import logging
import sys
from pathlib import Path

from infrastructure.oss_admin import USER_SITE

if str(USER_SITE) not in sys.path:
    sys.path.insert(0, str(USER_SITE))

logger = logging.getLogger(__name__)

_KEYS = ("OSS_ACCESS_KEY_ID", "OSS_SECRET_ACCESS_KEY", "OSS_BUCKET", "OSS_ENDPOINT")
_LIFECYCLE_ID = "attach-30d"


def _read_env(env_path: Path) -> dict[str, str]:
    cfg: dict[str, str] = {}
    if env_path.exists():
        for line in env_path.read_text().splitlines():
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                cfg[k.strip()] = v.strip()
    return cfg


class AttachmentMirror:
    """oss2 直连(凭证复用 oss-share 托管 env);懒加载,未配置即禁用。
    derive_key 为静态方法:api 层经 app.state 实例调用,不 import 本模块
    (架构红线:上层不碰 infrastructure)。"""

    def __init__(self, env_path: Path | None = None) -> None:
        self._env_path = env_path or Path.home() / ".config" / "oss-share" / "env"
        self._bucket = None
        self._oss2 = None
        self._inited = False
        self._tasks: set[asyncio.Task[None]] = set()  # 后台双写强引用防 GC

    @staticmethod
    def derive_key(local: Path, *, root: Path, tag: str) -> str | None:
        """本地绝对路径 → OSS key;不在根内返回 None(白名单语义同源)。"""
        try:
            rel = Path(local).resolve().relative_to(Path(root).resolve())
            return f"attach/{tag}/{rel.as_posix()}"
        except ValueError:
            return None

    def spawn_push(self, local: Path, *, root: Path, tag: str) -> None:
        """fire-and-forget 双写:调用方一行,引用由本对象持有(RUF006)。
        仅限 asyncio 线程调用;桥线程等无 loop 场景须由调用方回主 loop。"""
        try:
            t = asyncio.create_task(self.push(local, root=root, tag=tag))
        except RuntimeError:  # 防御:无事件循环线程(镜像降级,绝不打断主链)
            logger.warning("附件镜像 spawn 被拒(无事件循环线程): %s", local)
            return
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)

    def _ensure(self):
        """就绪返回 Bucket;未启用/配置缺失返回 None。首启含 oss2 导入。"""
        if self._inited:
            return self._bucket
        self._inited = True
        cfg = _read_env(self._env_path)
        if not all(cfg.get(k) for k in _KEYS):
            logger.info("附件镜像未启用(OSS 未配置)")
            return None
        import oss2

        self._oss2 = oss2
        auth = oss2.Auth(cfg["OSS_ACCESS_KEY_ID"], cfg["OSS_SECRET_ACCESS_KEY"])
        bucket = oss2.Bucket(auth, cfg["OSS_ENDPOINT"], cfg["OSS_BUCKET"])
        self._bucket = bucket
        try:  # 幂等生命周期:attach/ 前缀 30 天过期
            rule = oss2.models.LifecycleRule(
                _LIFECYCLE_ID, "attach/", status=oss2.models.LifecycleRule.ENABLED,
                expiry=oss2.models.LifecycleExpiration(days=30),
            )
            bucket.put_bucket_lifecycle(oss2.models.BucketLifecycle([rule]))
        except Exception as e:  # 规则失败不拦上传(旧规则可能已生效)
            logger.warning("attach 生命周期规则设置失败(不影响镜像): %s", e)
        return bucket

    async def push(self, local: Path, *, root: Path, tag: str) -> None:
        """异步双写:失败静默(镜像尽力而为,本地才是真相源)。"""
        key = self.derive_key(local, root=root, tag=tag)
        if key is None:
            return

        def _upload() -> None:
            # P1-8:_ensure 首启含 import oss2 与生命周期 HTTP,一并进线程
            bucket = self._ensure()
            if bucket is None:
                return
            bucket.put_object_from_file(key, str(local))

        try:
            await asyncio.to_thread(_upload)
        except Exception as e:
            logger.warning("附件镜像失败(%s): %s", key, str(e)[:200])

    def fetch(self, key: str):
        """回源:对象存在返回可迭代流(同步 oss2 对象,端点侧 to_thread 读);
        不存在/未启用返回 None。"""
        bucket = self._ensure()
        if bucket is None:
            return None
        import oss2

        try:
            return bucket.get_object(key)
        except oss2.exceptions.NoSuchKey:
            return None
        except Exception as e:
            logger.warning("附件回源失败(%s): %s", key, str(e)[:200])
            return None
