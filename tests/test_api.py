# -*- coding: utf-8 -*-
"""API 集成测试。跑在真 Postgres + 真连接池上 —— 防爆破那个 bug 只有在
真连接池里才会暴露（隐式事务 + 异常回滚吞掉审计写入），mock 测不出来。"""
import os

import pytest

pytestmark = pytest.mark.skipif(not os.environ.get("DATABASE_URL"),
                                reason="需要 DATABASE_URL 指向测试库")

GOOD_PW = "Abcdefghij1!"
@pytest.fixture()
def client(monkeypatch, reset_db):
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
    reset_db(conn)                   # 内含「必须是 _test 库」的护栏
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


def test_ip_throttle_can_be_disabled_when_real_ip_is_unavailable(monkeypatch, reset_db):
    """反代拿不到真实客户端 IP 时（OrbStack NAT），IP 维度必须可关，
    否则所有人共用一个来源地址，一人触发封禁全员连坐。账号维度仍须生效。"""
    import importlib

    from fastapi.testclient import TestClient

    monkeypatch.setenv("LOGIN_IP_MAX_FAILS", "0")
    monkeypatch.setenv("LOGIN_EMAIL_MAX_FAILS", "5")
    monkeypatch.setenv("TRUSTED_PROXY_HOPS", "0")
    from api import auth as auth_mod
    importlib.reload(auth_mod)
    from api import main as main_mod
    importlib.reload(main_mod)

    from core import store
    conn = store.connect(os.environ["DATABASE_URL"])
    reset_db(conn)

    with TestClient(main_mod.app) as c:
        code = auth_mod.new_invite_code()
        with conn.transaction():
            conn.execute("INSERT INTO invites (code) VALUES (%s)", (code,))
        c.post("/api/auth/register", json={"email": "a@b.co", "display_name": "甲",
                                           "password": GOOD_PW, "invite_code": code})
        c.post("/api/auth/logout")

        # 同一个（伪造的）来源地址上，20 次失败也不该锁住 IP 维度
        for _ in range(20):
            c.post("/api/auth/login", json={"email": "spray-%d@b.co" % _,
                                            "password": "WrongPass1!"})
        assert c.post("/api/auth/login",
                      json={"email": "a@b.co", "password": GOOD_PW}).status_code == 200

        # 账号维度仍然生效
        for _ in range(5):
            c.post("/api/auth/login", json={"email": "a@b.co", "password": "WrongPass1!"})
        assert c.post("/api/auth/login",
                      json={"email": "a@b.co", "password": GOOD_PW}).status_code == 429
    conn.close()


# ---------------- 通知渠道 ----------------
def _login(client):
    from api import auth as auth_mod
    code = auth_mod.new_invite_code()
    with client.db.transaction():
        client.db.execute("INSERT INTO invites (code) VALUES (%s)", (code,))
    client.post("/api/auth/register", json={"email": "ch@b.co", "display_name": "甲",
                                            "password": GOOD_PW, "invite_code": code})


def test_channel_crud_and_secret_masking(client):
    _login(client)
    secret = "SEC70500445d1f5ae07f6a67d65da59b3b7a0c9c206336bd24cb892a6d774ddd48d"
    r = client.post("/api/channels", json={
        "kind": "dingtalk", "name": "钉钉群",
        "config": {"webhook": "https://oapi.dingtalk.com/robot/send?access_token=abc",
                   "secret": secret}})
    assert r.status_code == 200, r.text
    ch = r.json()["channel"]

    # 明文绝不回传
    assert secret not in r.text
    assert "····" in ch["config"]["secret"]

    listing = client.get("/api/channels").json()
    assert [c["name"] for c in listing["channels"]] == ["钉钉群"]
    assert set(listing["kinds"]) == {"feishu", "dingtalk", "email"}

    # 改名时回传的是掩码，不能把真密钥覆盖掉
    r = client.patch("/api/channels/%d" % ch["id"],
                     json={"name": "钉钉群2", "config": ch["config"]})
    assert r.status_code == 200
    stored = client.db.execute("SELECT config FROM notify_channels WHERE id = %s",
                               (ch["id"],)).fetchone()["config"]
    assert stored["secret"] == secret, "掩码回写把密钥覆盖了"

    assert client.patch("/api/channels/%d" % ch["id"],
                        json={"enabled": False}).json()["channel"]["enabled"] is False
    assert client.delete("/api/channels/%d" % ch["id"]).status_code == 200
    assert client.get("/api/channels").json()["channels"] == []


def test_channel_validation_rejects_bad_config(client):
    _login(client)
    bad = [
        ({"kind": "dingtalk", "name": "a", "config": {"webhook": "https://x"}}, "secret"),
        ({"kind": "feishu", "name": "b", "config": {"webhook": "http://x"}}, "https"),
        ({"kind": "email", "name": "c", "config": {"smtp_host": "s", "username": "u",
                                                   "password": "p", "from_addr": "a@b.co"}}, "to_addrs"),
        ({"kind": "sms", "name": "d", "config": {}}, "不支持"),
    ]
    for payload, hint in bad:
        r = client.post("/api/channels", json=payload)
        assert r.status_code == 400, payload
        assert hint in r.json()["error"], (hint, r.text)


def test_duplicate_channel_name_rejected(client):
    _login(client)
    cfg = {"kind": "feishu", "name": "重名", "config": {"webhook": "https://x"}}
    assert client.post("/api/channels", json=cfg).status_code == 200
    assert client.post("/api/channels", json=cfg).status_code == 409


def test_channels_require_login(client):
    assert client.get("/api/channels").status_code == 401
    assert client.post("/api/channels", json={"kind": "feishu", "name": "x",
                                              "config": {}}).status_code == 401
