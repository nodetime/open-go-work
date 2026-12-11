"""迁移编号顺延后的存量库修复。

云端主干的 e020(多租户)/e021(项目 slug)先于本分支合入,本分支原 e020-e023 顺延为
e022-e025。按旧编号跑过本分支迁移的库,alembic_version 停在 e020-e023,但 project 表
没有主干迁移才加的 slug 列:直接 upgrade 会把主干 e020/e021 整段跳过,之后任何项目查询
都缺列。判据(两条同时成立才修):版本号落在顺延区间,且 project 表存在却没有 slug 列。
修法:版本戳回 e019 再升级——e022-e025 都带「表/列已存在则跳过」守卫,可安全重放。
"""
import logging

import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from sqlalchemy.engine import Engine

logger = logging.getLogger(__name__)

# 编号顺延前后含义不同的版本号;e019 是两条链共同的分叉点
RENUMBERED_VERSIONS = frozenset({"e020", "e021", "e022", "e023", "e024", "e025"})
FORK_POINT = "e019"


def repair_renumbered_chain(engine: Engine, cfg: Config) -> bool:
    """需要时把版本戳回分叉点,返回是否做了修复。无 alembic_version 表一律不动。"""
    inspector = sa.inspect(engine)
    if not inspector.has_table("alembic_version") or not inspector.has_table("project"):
        return False
    with engine.connect() as conn:
        rows = conn.execute(sa.text("SELECT version_num FROM alembic_version"))
        versions = {row[0] for row in rows}
    if not versions & RENUMBERED_VERSIONS:
        return False
    if "slug" in {column["name"] for column in inspector.get_columns("project")}:
        return False
    logger.warning(
        "migration chain renumbered: db stamped %s but project has no slug; "
        "restamp to %s and replay", sorted(versions), FORK_POINT)
    command.stamp(cfg, FORK_POINT)
    return True
