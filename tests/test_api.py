# -*- coding: utf-8 -*-
"""API 集成测试。跑在真 Postgres + 真连接池上 —— 防爆破那个 bug 只有在
真连接池里才会暴露（隐式事务 + 异常回滚吞掉审计写入），mock 测不出来。"""
import os

import pytest

pytestmark = pytest.mark.skipif(not os.environ.get("DATABASE_URL"),
                                reason="需要 DATABASE_URL 指向测试库")

GOOD_PW = "Abcdefghij1!"
TABLES = ("outbox", "shows", "movies", "catalog_items", "fetch_log", "meta",
          "login_attempts", "invites", "users", "cinemas")


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setenv("TRUSTED_PROXY_HOPS", "1")
    monkeypatch.setenv("INVITE_REQUIRED", "true")
    import importlib

    from fastapi.testclient import TestClient

    from api import auth as auth_mod
    importlib.reload(auth_mod)
    from api import main as main_mod
    importlib.reload(main_mod)

    from core import store
    conn = store.connect(os.environ["DATABASE_URL"])
    with conn.transaction():
        conn.execute("TRUNCATE %s RESTART IDENTITY CASCADE" % ", ".join(TABLES))
    conn.close()

    with TestClient(main_mod.app) as c:
        c.db = store.connect(os.environ["DATABASE_URL"])
        yield c
        c.db.close()


def invite(client, days=7):
    from api import auth as auth_mod
    code = auth_mod.new_invite_code()
    with client.db.transaction():
        client.db.execute(
            "INSERT INTO invites (code, expires_at) "
            "VALUES (%s, now() + make_interval(days => %s))", (code, days))
    return code


def register(client, email="a@b.co", pw=GOOD_PW, code=None, name="甲"):
    return client.post("/api/auth/register", json={
        "email": email, "display_name": name, "password": pw,
        "invite_code": code or ""})


def login(client, email="a@b.co", pw=GOOD_PW, ip="203.0.113.9"):
    return client.post("/api/auth/login", json={"email": email, "password": pw},
                       headers={"X-Forwarded-For": "%s, 10.77.0.1" % ip})


def test_register_requires_valid_invite(client):
    assert register(client).status_code == 400
    assert register(client, code="nope").status_code == 400
    assert register(client, code=invite(client)).status_code == 200


def test_register_rejects_weak_password_and_bad_email(client):
    assert register(client, pw="abcdefghij1", code=invite(client)).status_code == 400
    assert register(client, email="nope", code=invite(client)).status_code == 400


def test_invite_is_single_use(client):
    code = invite(client)
    assert register(client, email="x@b.co", code=code).status_code == 200
    assert register(client, email="y@b.co", code=code).status_code == 400


def test_duplicate_email_is_rejected_case_insensitively(client):
    register(client, email="Dup@b.co", code=invite(client))
    assert register(client, email="dup@B.co", code=invite(client)).status_code == 409


def test_session_cookie_gates_protected_endpoints(client):
    assert client.get("/api/stats").status_code == 401
    register(client, code=invite(client))
    assert client.get("/api/stats").status_code == 200       # 注册即登录
    assert client.post("/api/auth/logout").status_code == 200
    assert client.get("/api/stats").status_code == 401


def test_health_needs_no_auth(client):
    assert client.get("/api/health").status_code == 200


def test_failed_logins_are_recorded_then_lock_the_account(client):
    """回归：审计写入必须在 HTTPException 之后仍然存活，否则防爆破形同虚设。"""
    register(client, code=invite(client))
    client.post("/api/auth/logout")

    for _ in range(5):
        assert login(client, pw="WrongPass1!").status_code == 401

    recorded = client.db.execute(
        "SELECT count(*) AS n FROM login_attempts WHERE NOT ok").fetchone()["n"]
    assert recorded == 5, "失败尝试没落库，防爆破会失效"

    # 超过邮箱阈值后，连正确密码也必须被拒
    locked = login(client)
    assert locked.status_code == 429, locked.text
    assert "失败次数过多" in locked.json()["error"]


def test_lockout_does_not_spill_to_other_accounts_or_ips(client):
    register(client, email="a@b.co", code=invite(client))
    register(client, email="other@b.co", code=invite(client))
    client.post("/api/auth/logout")
    for _ in range(5):
        login(client, email="a@b.co", pw="WrongPass1!", ip="203.0.113.9")
    # 换账号 + 换 IP 不该被连坐
    assert login(client, email="other@b.co", ip="198.51.100.7").status_code == 200


def test_real_client_ip_is_recorded_not_the_gateway(client):
    register(client, code=invite(client))
    client.post("/api/auth/logout")
    login(client, pw="WrongPass1!", ip="203.0.113.9")
    ips = [r["ip"] for r in client.db.execute(
        "SELECT ip FROM login_attempts WHERE NOT ok").fetchall()]
    assert ips == ["203.0.113.9"], ips      # 不能记成 10.77.0.1 那一跳


def test_login_does_not_reveal_whether_email_exists(client):
    register(client, code=invite(client))
    client.post("/api/auth/logout")
    missing = login(client, email="ghost@b.co", pw="WrongPass1!")
    wrong = login(client, email="a@b.co", pw="WrongPass1!")
    assert missing.status_code == wrong.status_code == 401
    assert missing.json()["error"] == wrong.json()["error"]
