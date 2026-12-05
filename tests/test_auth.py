# -*- coding: utf-8 -*-
import importlib

import pytest

from api import auth


class Req:
    """最小化的 request 替身，只提供 client_ip 需要的两样东西。"""

    def __init__(self, peer, xff=None):
        self.client = type("C", (), {"host": peer})()
        self.headers = {"x-forwarded-for": xff} if xff else {}


def reload_with(monkeypatch, hops):
    monkeypatch.setenv("TRUSTED_PROXY_HOPS", str(hops))
    return importlib.reload(auth)


def test_password_rules():
    assert auth.password_problem("short") == "密码至少 10 位"
    assert auth.password_problem("alllowercaseonly") is not None     # 只有一类
    assert auth.password_problem("Abcdefghij1") is None              # 三类
    assert auth.password_problem("Abcdefghij1!") is None             # 四类
    assert auth.password_problem("x" * 201) == "密码过长"


def test_email_rules():
    assert auth.email_problem("a@b.co") is None
    for bad in ("", "nope", "a@b", "a b@c.co", "a@@b.co"):
        assert auth.email_problem(bad) is not None


def test_hash_roundtrip_and_rejects_wrong_password():
    h = auth.hash_password("Abcdefghij1!")
    assert h != "Abcdefghij1!" and h.startswith("$argon2")
    assert auth.verify_password(h, "Abcdefghij1!")
    assert not auth.verify_password(h, "Abcdefghij1?")
    assert not auth.verify_password("not-a-hash", "Abcdefghij1!")


def test_jwt_roundtrip_and_rejects_tampering():
    token = auth.make_token(7, "a@b.co")
    assert auth.read_token(token)["sub"] == "7"
    assert auth.read_token(token + "x") is None
    assert auth.read_token("garbage") is None


# 这组是重点：XFF 配错会导致所有人共用一个 IP，一人触发封禁全员连坐。
def test_client_ip_ignores_xff_when_no_proxy_declared(monkeypatch):
    mod = reload_with(monkeypatch, 0)
    # 不声明可信代理时，伪造的 XFF 必须被忽略
    assert mod.client_ip(Req("10.0.0.1", "1.2.3.4")) == "10.0.0.1"
    assert mod.client_ip(Req("10.0.0.1")) == "10.0.0.1"


def test_client_ip_takes_client_hop_behind_one_proxy(monkeypatch):
    mod = reload_with(monkeypatch, 1)
    # 本项目拓扑：Caddy 写入真实客户端 → web nginx 追加自己的对端
    assert mod.client_ip(Req("172.18.0.5", "203.0.113.9, 10.77.0.1")) == "203.0.113.9"
    # XFF 缺失时退回 TCP 对端，而不是崩掉
    assert mod.client_ip(Req("172.18.0.5")) == "172.18.0.5"


def test_client_ip_cannot_be_spoofed_past_declared_hops(monkeypatch):
    mod = reload_with(monkeypatch, 1)
    # 攻击者自带 XFF：我们只取「倒数第 hops+1 跳」，攻击者注入的值会被挤到左边而不被采用
    got = mod.client_ip(Req("172.18.0.5", "9.9.9.9, 203.0.113.9, 10.77.0.1"))
    assert got == "203.0.113.9", got


def test_invite_codes_are_unique_and_urlsafe():
    codes = {auth.new_invite_code() for _ in range(200)}
    assert len(codes) == 200
    assert all(c.replace("-", "").replace("_", "").isalnum() for c in codes)


@pytest.fixture(autouse=True)
def _restore(monkeypatch):
    yield
    monkeypatch.setenv("TRUSTED_PROXY_HOPS", "0")
    importlib.reload(auth)
