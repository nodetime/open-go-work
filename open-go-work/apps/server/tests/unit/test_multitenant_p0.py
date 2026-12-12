"""多租户 P0 基座:e020 迁移与数据迁移、密码、仓储隔离、session 认证、orgs API。

方案 docs/multitenant-platform-design.md:微信只是 IM 通道子域的一个
provider(sender 降级为可选回信地址),归属=tenant_id+owner_user_id;
require_admin 双轨(X-Admin-Key ∥ ogw_session superadmin)。
"""
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from fastapi.testclient import TestClient

SERVER_ROOT = Path(__file__).resolve().parents[2]


def run(db: Path, rev: str, monkeypatch) -> None:
    monkeypatch.setenv("OGW_DB_PATH", str(db))
    cfg = Config(str(SERVER_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(SERVER_ROOT / "migrations"))
    command.upgrade(cfg, rev)


def base_at_e019(db: Path, monkeypatch) -> sa.Engine:
    """真实库形态:create_all 建齐全部表后 stamp 到 e019(混合史:链上
    e011 等版本是裸 ALTER,空库直跑必断——生产库从来不是纯迁移养的)。"""
    import infrastructure.repositories  # noqa: F401 -- 注册全部 Row 进 metadata
    from infrastructure.db_base import Base

    eng = sa.create_engine(f"sqlite:///{db}")
    Base.metadata.create_all(eng)
    cfg = Config(str(SERVER_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(SERVER_ROOT / "migrations"))
    monkeypatch.setenv("OGW_DB_PATH", str(db))
    command.stamp(cfg, "e019")
    return eng


# ---------------------------------------------------------------- 迁移

def test_e020_数据迁移_归属换血与超管播种(tmp_path, monkeypatch):
    monkeypatch.setenv("OGW_ADMIN_USER", "boss")
    monkeypatch.setenv("OGW_ADMIN_PASSWORD", "s3cret-pass")
    db = tmp_path / "db.sqlite"
    eng = base_at_e019(db, monkeypatch)
    with eng.begin() as c:
        c.execute(sa.text(
            "INSERT INTO project (sender,name,cwd,executor,created_at,slug) VALUES"
            " ('wxid_admin@im.wechat','默认','/tmp/a','local',CURRENT_TIMESTAMP,'s1'),"
            " ('wxid_admin@im.wechat','side','/tmp/b','local',CURRENT_TIMESTAMP,'s2'),"
            " ('wxid_e2e','e2e-check','/tmp/c','local',CURRENT_TIMESTAMP,'s3')"))
        c.execute(sa.text(
            "INSERT INTO contact (sender,display_name,context_token,updated_at)"
            " VALUES ('wxid_admin@im.wechat','老板','',CURRENT_TIMESTAMP)"))
    run(db, "e020", monkeypatch)
    with eng.begin() as c:
        # plan 播种三档
        names = [r[0] for r in c.execute(sa.text(
            "SELECT name FROM plan ORDER BY id")).all()]
        assert names == ["free", "pro", "ent"]
        # ent 月 token 必须 > pro(seed 数值反了的回归锁)
        pro_q, ent_q = c.execute(sa.text(
            "SELECT (SELECT monthly_token_quota FROM plan WHERE name='pro'),"
            " (SELECT monthly_token_quota FROM plan WHERE name='ent')")).one()
        assert ent_q > pro_q
        # 两个 user:「默认」唯一持有者=管理员(评审 #1);e2e 不提权不落密码
        rows = c.execute(sa.text(
            "SELECT username, is_superadmin, password_hash FROM users"
            " ORDER BY id")).all()
        assert ("boss", 1, rows[0][2]) in rows and ("wxid_e2e", 0, "") in rows
        assert sum(r[1] for r in rows) == 1  # superadmin 硬上限 1
        # plan_id 全部 NOT NULL 已挂(评审 #5)
        nulls = c.execute(sa.text(
            "SELECT COUNT(*) FROM tenant WHERE plan_id IS NULL")).scalar()
        assert nulls == 0
        # 微信身份挂在 user 上(通道身份→人)
        ident = c.execute(sa.text(
            "SELECT u.username, i.provider FROM user_identity i"
            " JOIN users u ON u.id=i.user_id ORDER BY u.id")).all()
        assert ("boss", "wechat") in ident and ("wxid_e2e", "wechat") in ident
        # 个人租户 + owner membership
        t = c.execute(sa.text(
            "SELECT t.slug, t.owner_user_id, m.role FROM tenant t"
            " JOIN membership m ON m.tenant_id=t.id")).all()
        assert len(t) == 2 and all(r[2] == "owner" for r in t)
        assert any(r[0] == "boss" for r in t)
        # 项目归属回填:同 sender 的两个项目同租户
        back = c.execute(sa.text(
            "SELECT p.name, p.tenant_id IS NOT NULL, p.owner_user_id IS NOT NULL"
            " FROM project p ORDER BY p.id")).all()
        assert all(r[1] and r[2] for r in back)
        assert back[0][1] == back[1][1]  # 默认/side 同租户
        # sender 列已可空(schema 语义先行)
        c.execute(sa.text(
            "INSERT INTO project (sender,name,cwd,executor,created_at,slug)"
            " VALUES (NULL,'web-only','/tmp/d','local',CURRENT_TIMESTAMP,'web-only')"))
    eng.dispose()


def test_e020_多sender歧义_不提权任何人(tmp_path, monkeypatch):
    """评审 #1:两个 sender 都有「默认」项目(自动开户痕迹),无法唯一
    判定管理员 → 不播种 superadmin、不落任何密码,留人工配置
    OGW_ADMIN_SENDER 重跑补——绝不静默提权。"""
    monkeypatch.delenv("OGW_ADMIN_SENDER", raising=False)
    db = tmp_path / "db.sqlite"
    eng = base_at_e019(db, monkeypatch)
    with eng.begin() as c:
        c.execute(sa.text(
            "INSERT INTO project (sender,name,cwd,executor,created_at,slug) VALUES"
            " ('wxid_a','默认','/tmp/a','local',CURRENT_TIMESTAMP,'aa'),"
            " ('wxid_b','默认','/tmp/b','local',CURRENT_TIMESTAMP,'bb')"))
    run(db, "e020", monkeypatch)
    with eng.begin() as c:
        rows = c.execute(sa.text(
            "SELECT is_superadmin, password_hash FROM users")).all()
        assert rows and all(r == (0, "") for r in rows)  # 全普通、无密码
    eng.dispose()


def test_e020_幂等_重复跑不重复造人(tmp_path, monkeypatch):
    monkeypatch.setenv("OGW_ADMIN_USER", "boss")
    db = tmp_path / "db.sqlite"
    eng = base_at_e019(db, monkeypatch)
    with eng.begin() as c:
        c.execute(sa.text(
            "INSERT INTO project (sender,name,cwd,executor,created_at,slug) VALUES"
            " ('wxid_x','默认','/tmp/x','local',CURRENT_TIMESTAMP,'xx')"))
    run(db, "e020", monkeypatch)
    from infrastructure.tenant_store import seed_multitenant_legacy
    seed_multitenant_legacy(eng)  # 迁移后补插的旧数据:补迁
    seed_multitenant_legacy(eng)  # 再跑:不重复造
    with eng.begin() as c:
        n_users = c.execute(sa.text("SELECT COUNT(*) FROM users")).scalar()
        n_tenants = c.execute(sa.text("SELECT COUNT(*) FROM tenant")).scalar()
        n_member = c.execute(sa.text("SELECT COUNT(*) FROM membership")).scalar()
        plan_rows = c.execute(sa.text("SELECT COUNT(*) FROM plan")).scalar()
    assert n_users == 1 and n_tenants == 1 and n_member == 1
    assert plan_rows == 3  # plan 播种也幂等
    eng.dispose()


# ---------------------------------------------------------------- 密码

def test_重置密码_默认123456_重置后可登录(app):
    _a, store = app
    boss = store.create_user(username="boss", password="p", superadmin=True)
    u = store.create_user(username="alice", password="pass-2")
    c = client_of(_a)
    t = store.create_tenant(name="甲", slug="a", owner_user_id=boss.id)
    store.add_member(t.id, u.id, "member")
    # 详情带账号与平台管理员徽章位
    d = c.get("/api/orgs/a").json()
    row = next(m for m in d["members"] if m["username"] == "boss")
    assert row["is_superadmin"] is True
    row_alice = next(m for m in d["members"] if m["username"] == "alice")
    assert row_alice["is_superadmin"] is False
    # 重置为默认密码
    r = c.post(f"/api/orgs/a/members/{u.id}/reset-password")
    assert r.status_code == 200 and r.json()["password"] == "123456"
    c2 = TestClient(_a)
    lr = c2.post("/api/auth/login",
                 json={"username": "alice", "password": "123456"})
    assert lr.status_code == 200  # 新密码可登录
    # 非成员 404
    other = store.create_user(username="ghost", password="pass-9")
    assert c.post(f"/api/orgs/a/members/{other.id}/reset-password").status_code == 404


def test_superadmin_硬上限1(app):
    _a, store = app
    store.create_user(username="boss", password="p", superadmin=True)
    with pytest.raises(ValueError):
        store.create_user(username="second", password="p", superadmin=True)


def test_密码_往返与坏格式():
    from domain.tenant import hash_password, verify_password

    h = hash_password("pass-word-123")
    assert h.startswith("scrypt$")
    assert verify_password("pass-word-123", h)
    assert not verify_password("wrong", h)
    assert not verify_password("x", "not-a-hash")
    assert not verify_password("x", "")


# ---------------------------------------------------------------- 仓储与 API

@pytest.fixture()
def app(tmp_path):
    from infrastructure.db import make_engine
    from infrastructure.db_base import Base
    from infrastructure.tenant_store import SqliteTenantStore

    eng = make_engine(f"sqlite:///{tmp_path/'t.db'}")
    Base.metadata.create_all(eng)
    a = FastAPI()
    from api.routers import tenant as tenant_router
    a.include_router(tenant_router.router)

    class S:
        admin_key = "k"

    a.state.settings = S()
    store = SqliteTenantStore(eng)
    from infrastructure.tenant_store import _SEED_PLANS
    store.seed_plans(_SEED_PLANS)
    a.state.tenant_store = store
    a.state.db_engine = eng
    return a, store


def client_of(_a) -> TestClient:
    return TestClient(_a, headers={"x-admin-key": "k"})


def test_登录_错密码401_对密码发cookie且me可见(app):
    _a, store = app
    store.create_user(username="boss", password="right-pass", superadmin=True)
    c = client_of(_a)
    r = c.post("/api/auth/login", json={"username": "boss", "password": "bad"})
    assert r.status_code == 401
    assert "set-cookie" not in r.headers

    r = c.post("/api/auth/login", json={"username": "boss", "password": "right-pass"})
    assert r.status_code == 200
    assert "ogw_session=" in r.headers.get("set-cookie", "")
    assert "HttpOnly" in r.headers["set-cookie"]
    me = c.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json()["user"]["username"] == "boss"
    assert me.json()["user"]["is_superadmin"] is True
    # 登出后会话失效
    c.post("/api/auth/logout")
    assert c.get("/api/auth/me").status_code == 401


def test_鉴权双轨_session可过管理端点_key轨照旧(app):
    _a, store = app
    store.create_user(username="boss", password="p", superadmin=True)
    c_key = TestClient(_a, headers={"x-admin-key": "k"})
    assert c_key.get("/api/plans").status_code == 200  # 旧轨不变

    c_ses = TestClient(_a)  # 无 key:纯 cookie
    assert c_ses.get("/api/plans").status_code == 401  # 未登录不行
    c_ses.post("/api/auth/login", json={"username": "boss", "password": "p"})
    assert c_ses.get("/api/plans").status_code == 200  # session 过


def test_orgs_全链_建租户加成员改plan设覆盖(app):
    _a, store = app
    store.create_user(username="boss", password="p", superadmin=True)
    store.create_user(username="alice", password="pass-2")
    c = client_of(_a)

    r = c.post("/api/orgs", json={"name": "深蓝科技", "plan_name": "pro"})
    assert r.status_code == 200
    slug = r.json()["org"]["slug"]
    assert slug and slug != ""

    # 建租户时 owner(session 的 superadmin)自动入组
    d = c.get(f"/api/orgs/{slug}").json()
    assert d["plan"]["name"] == "pro"
    assert any(m["username"] == "boss" and m["role"] == "owner" for m in d["members"])

    # 加成员(已存在的 alice)+ 改角色 + 移除
    r = c.post(f"/api/orgs/{slug}/members",
               json={"username": "alice", "password": "pass-2", "role": "member"})
    assert r.status_code == 200
    assert c.post(f"/api/orgs/{slug}/members",
                  json={"username": "alice", "password": "pass-2",
                        "role": "member"}).status_code == 409  # 重复加
    alice_id = r.json()["member"]["user_id"]
    assert c.patch(f"/api/orgs/{slug}/members/{alice_id}",
                   json={"role": "admin"}).status_code == 200
    # owner 不可移除、不可经 set_role 降级(评审 #2:双源分裂收口)
    boss_id = next(m["user_id"] for m in
                   c.get(f"/api/orgs/{slug}").json()["members"]
                   if m["username"] == "boss")
    assert c.delete(f"/api/orgs/{slug}/members/{boss_id}").status_code == 400
    assert c.patch(f"/api/orgs/{slug}/members/{boss_id}",
                   json={"role": "member"}).status_code == 404
    # 第二 owner 不可经 member_add 授予
    assert c.post(f"/api/orgs/{slug}/members",
                  json={"username": "alice2", "password": "pass-3",
                        "role": "owner"}).status_code == 409

    # plan 切换 + 限额覆盖(null 清除)
    assert c.patch(f"/api/orgs/{slug}",
                   json={"plan_name": "ent", "ovr_max_members": 20}).status_code == 200
    d = c.get(f"/api/orgs/{slug}").json()
    assert d["plan"]["name"] == "ent"
    assert d["org"]["ovr"]["max_members"] == 20
    assert c.patch(f"/api/orgs/{slug}",
                   json={"ovr_max_members": None}).status_code == 200
    assert c.get(f"/api/orgs/{slug}").json()["org"]["ovr"]["max_members"] is None


def test_隔离_成员视角只含本租户(app):
    _a, store = app
    u1 = store.create_user(username="u1", password="p")
    u2 = store.create_user(username="u2", password="p")
    t1 = store.create_tenant(name="甲", slug="a", owner_user_id=u1.id)
    t2 = store.create_tenant(name="乙", slug="b", owner_user_id=u2.id)
    store.add_member(t2.id, u1.id, "member")  # u1 跨租户(业界常态)
    m1 = store.members_of(t1.id)
    m2 = store.members_of(t2.id)
    assert [m.username for m in m1] == ["u1"]
    assert sorted(m.username for m in m2) == ["u1", "u2"]
    assert all(m.role == "owner" for m in m1)
    # owner 保护:不可移除、不可降级(评审 #2)
    assert store.remove_member(t1.id, u1.id) is False
    assert store.set_role(t1.id, u1.id, "member") is False
    assert store.add_member(t1.id, u2.id, "owner") is None  # 第二 owner 拒
    assert store.remove_member(t2.id, u1.id) is True


def test_e021_项目双名_slug必填唯一_中文名缺省pro前缀(tmp_path, monkeypatch):
    """英文名必填全局唯一;中文显示名缺省 pro-{slug};sender 可空,
    空则挂当前登录用户(退超管)的个人租户。"""
    monkeypatch.setenv("OGW_ADMIN_USER", "boss")
    monkeypatch.delenv("OGW_ADMIN_SENDER", raising=False)
    db = tmp_path / "db.sqlite"
    eng = base_at_e019(db, monkeypatch)
    with eng.begin() as c:
        c.execute(sa.text(
            "INSERT INTO project (sender,name,cwd,executor,created_at,slug)"
            " VALUES ('wxid_boss@x','默认','/tmp/a','local',CURRENT_TIMESTAMP,'legacy')"))
    run(db, "e021", monkeypatch)
    with eng.begin() as c:
        # 存量回填:非法英文「默认」→ p-{id};合法英文沿用
        slugs = {r[0]: r[1] for r in c.execute(
            sa.text("SELECT name, slug FROM project")).all()}
        assert slugs["默认"] == "p-1"
    eng.dispose()

    # 端点:API 契约(经 TestClient 挂真路由)
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from api.routers import tenant as tenant_router
    from api.routes import router as main_router
    from infrastructure.repositories import SqliteProjectStore
    from infrastructure.tenant_store import SqliteTenantStore

    a = FastAPI()
    a.include_router(main_router)
    a.include_router(tenant_router.router)

    class S:
        admin_key = "k"

    a.state.settings = S()
    store = SqliteTenantStore(eng)
    a.state.tenant_store = store
    a.state.db_engine = eng
    a.state.projects = SqliteProjectStore(eng, work_root=tmp_path / "work")
    # 播种超管+个人租户(身份用 local 登录)
    # 迁移(e020)已播种超管 boss(单 sender 判定,硬上限 1 不手建)
    u = store.user_by_name("boss")
    assert u is not None and u.is_superadmin
    c2 = TestClient(a, headers={"x-admin-key": "k"})
    # 1) 中文名缺省 → pro-{slug}
    r = c2.post("/api/projects", params={"slug": "my-shop"})
    assert r.status_code == 200
    assert r.json()["project"]["name"] == "pro-my-shop"
    # 2) 中文名指定(中文 ≤30)
    r = c2.post("/api/projects", params={"slug": "shop2", "name": "店铺运营"})
    assert r.json()["project"]["name"] == "店铺运营"
    # 3) slug 撞名 409
    assert c2.post("/api/projects", params={"slug": "my-shop"}).status_code == 409
    # 4) 非法 slug 400
    assert c2.post("/api/projects", params={"slug": "Bad_Name"}).status_code == 400
    # 5) sender 空的项目挂超管个人租户
    with eng.begin() as cc:
        row = cc.execute(sa.text(
            "SELECT tenant_id, owner_user_id FROM project WHERE slug='my-shop'")).one()
        assert row[0] is not None and row[1] == u.id
    eng.dispose()


def test_e020_真实e019项目表结构带数据_升到head不炸(tmp_path, monkeypatch):
    """base_at_e019 用最新 ORM create_all 建表,project 表里早有 slug/node_id,会掩盖一个真问题:
    e020 的数据迁移若用 ORM 查 project,老库(project 还没有 slug)直接 no such column,
    且 SQLite 里 batch 重建留下的 _alembic_tmp_project 让重跑也卡死。
    这里把 project 还原成 e019 的真实形态(无 slug、无 tenant、无 node_id)再升级。"""
    import infrastructure.repositories  # noqa: F401 -- 注册全部 Row
    from infrastructure.db_base import Base

    db = tmp_path / "legacy.sqlite"
    eng = sa.create_engine(f"sqlite:///{db}")
    Base.metadata.create_all(eng)
    with eng.begin() as c:
        c.execute(sa.text("DROP TABLE project"))
        c.execute(sa.text(
            "CREATE TABLE project (id INTEGER PRIMARY KEY AUTOINCREMENT,"
            " sender VARCHAR(64) NOT NULL,"
            " name VARCHAR(32) NOT NULL, cwd VARCHAR(256) NOT NULL, executor VARCHAR(16) NOT NULL,"
            " current_session_id INTEGER, langfuse_project_id VARCHAR(64),"
            " observability_enabled INTEGER NOT NULL DEFAULT 0, created_at DATETIME NOT NULL,"
            " UNIQUE (sender, name))"))
        c.execute(sa.text(
            "INSERT INTO project (sender,name,cwd,executor,created_at) VALUES"
            " ('wxid_admin','默认','/tmp/a','local',CURRENT_TIMESTAMP),"
            " ('wxid_admin','side','/tmp/b','local',CURRENT_TIMESTAMP)"))
    cfg = Config(str(SERVER_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(SERVER_ROOT / "migrations"))
    monkeypatch.setenv("OGW_DB_PATH", str(db))
    command.stamp(cfg, "e019")

    command.upgrade(cfg, "head")

    with eng.begin() as c:
        rows = c.execute(sa.text(
            "SELECT name, slug, tenant_id, owner_user_id, node_id FROM project ORDER BY id")).all()
        assert [r[0] for r in rows] == ["默认", "side"]
        assert rows[1][1] == "side" and rows[0][1].startswith("p-")  # e021 回填的英文名
        assert all(r[2] is not None and r[3] is not None for r in rows)  # e020 回填的归属
        assert all(r[4] is None for r in rows)  # e023 新增列,存量为服务器项目
        assert c.execute(sa.text("SELECT version_num FROM alembic_version")).scalar_one() == "e030"
