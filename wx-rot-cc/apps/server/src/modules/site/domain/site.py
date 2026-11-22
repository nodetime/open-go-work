"""站点领域值对象与错误族(ADR-013):临时站点发布 + 全局端口登记。

本模块是 §0 共享契约的实现地:B 代理(IM/MCP 控制面)按这里的签名消费,
签名一个字不许改——新增符号可以,改既有签名必须过计划评审。
domain 只管规则与值对象:端口段、配额、探活阈值是产品常量;存储与
systemd 是 infrastructure 的事。
"""
from __future__ import annotations

import re
from dataclasses import dataclass

# ---- 常量(ADR-013 §2/§3:端口段避开 8300 平台 / 4600 网关 / 6768 orca)----
SITE_PORT_MIN, SITE_PORT_MAX = 4700, 4799
SITE_QUOTA_PER_PROJECT = 3  # 每项目站点硬配额
PROBE_FAIL_LIMIT = 3  # 探活连续失败阈值:3 连败判 dead
SITE_PROBE_INTERVAL_SEC = 60  # 平台定时器全量探活周期

SITE_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")  # 站点名:英文/数字

SITE_STATUSES = ("registered", "running", "paused", "failed", "dead")
# registered → running ⇄ paused;failed/dead 终态可恢复重入(ADR §3.2)


@dataclass(frozen=True, slots=True)
class Site:
    """一条站点声明 + 运行态(项目级 sites/site.db 的行)。"""

    id: int
    project_id: int
    name: str
    dir: str  # 相对项目根的服务目录
    cmd: str
    port: int | None  # 分配后落值;NULL = 平台分配
    status: str  # registered/running/paused/failed/dead
    created_at: str
    updated_at: str
    last_probe_at: str
    probe_ok: bool | None


@dataclass(frozen=True, slots=True)
class PortEntry:
    """平台级端口登记一行(port_registry):全局仲裁真源的只读视图。"""

    port: int  # 全局唯一 = 仲裁依据
    project_id: int
    site_name: str
    bind_ip: str  # v1 恒 0.0.0.0,暴露面由部署机防火墙决定
    status: str  # running/paused/dead/released
    registered_at: str
    last_probe_at: str
    probe_ok: bool | None


def validate_site_name(name: str) -> tuple[bool, str]:
    """站点名轻校验:英文/数字开头,可带 - _,1-32 字节(ADR §3.1)。"""
    if SITE_NAME_RE.match(name):
        return True, ""
    return False, "站点名只认英文/数字(可带 - _),1-32 字符,字母或数字开头"


class SiteError(Exception):
    """站点能力错误基类(控制面三层同语义:IM/MCP/API 都映射它)。"""


class SiteQuotaExceeded(SiteError):
    """配额满:每项目站点数超 SITE_QUOTA_PER_PROJECT。"""


class SitePortConflict(SiteError):
    """端口冲突:occupied_by 指明占用者(登记行或段外进程),回执直接透传。"""

    def __init__(self, occupied_by: str) -> None:
        self.occupied_by = occupied_by
        super().__init__(f"端口被占用:{occupied_by}")


class SiteNotFound(SiteError):
    """站点不存在(名字打错/已删/项目不对)。"""


class SiteStartError(SiteError):
    """启动执行失败(systemd 起不来/启动后探活不通)。"""
