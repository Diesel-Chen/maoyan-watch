# -*- coding: utf-8 -*-
"""认证：argon2 口令、JWT（httpOnly cookie）、邀请码注册、按 IP+邮箱双维度防爆破。

真实客户端 IP 的坑（homelab/CLAUDE.md 记过教训）：请求要穿 Caddy → OrbStack NAT，
容器直接看到的 remote_addr 是网关地址。如果按那个地址计数，所有人共用一个 IP，
一人触发封禁就全员连坐。所以这里**只信任最外层可信代理注入的那一跳**，
跳数由 TRUSTED_PROXY_HOPS 显式声明 —— 不声明就不信任任何 XFF。
"""
import os
import re
import secrets
from datetime import datetime, timedelta, timezone

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError

JWT_SECRET = os.environ.get("JWT_SECRET", "")
JWT_ALG = "HS256"
SESSION_DAYS = int(os.environ.get("SESSION_DAYS", "14"))
COOKIE_NAME = "mw_session"
COOKIE_SECURE = os.environ.get("COOKIE_SECURE", "true").lower() != "false"

# 0 = 不信任 XFF，直接用 TCP 对端地址。部署在 Caddy 后面设 1。
TRUSTED_PROXY_HOPS = int(os.environ.get("TRUSTED_PROXY_HOPS", "0"))

INVITE_REQUIRED = os.environ.get("INVITE_REQUIRED", "true").lower() != "false"

# 防爆破阈值：同一 IP 15 分钟 10 次失败、同一邮箱 15 分钟 5 次失败即锁定。
# LOGIN_IP_MAX_FAILS=0 关闭 IP 维度 —— 当反代拿不到真实客户端 IP 时必须这么设，
# 否则所有人被算成同一个来源，一人触发封禁全员连坐。此时仅剩账号维度生效。
IP_WINDOW_MIN = int(os.environ.get("LOGIN_IP_WINDOW_MIN", "15"))
IP_MAX_FAILS = int(os.environ.get("LOGIN_IP_MAX_FAILS", "10"))
EMAIL_WINDOW_MIN = int(os.environ.get("LOGIN_EMAIL_WINDOW_MIN", "15"))
EMAIL_MAX_FAILS = int(os.environ.get("LOGIN_EMAIL_MAX_FAILS", "5"))

_hasher = PasswordHasher()
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s.]+\.[^@\s]+$")


def hash_password(raw):
    return _hasher.hash(raw)


def verify_password(stored, raw):
    try:
        _hasher.verify(stored, raw)
        return True
    except (VerifyMismatchError, InvalidHashError, ValueError):
        return False


def password_problem(raw):
    """返回不合格原因，合格返回 None。前端也做同样校验，这里是权威。"""
    if len(raw) < 10:
        return "密码至少 10 位"
    if len(raw) > 200:
        return "密码过长"
    kinds = sum(bool(re.search(p, raw)) for p in
                (r"[a-z]", r"[A-Z]", r"\d", r"[^\w\s]"))
    if kinds < 3:
        return "密码需包含小写、大写、数字、符号中的至少三类"
    return None


def email_problem(email):
    if not email or not EMAIL_RE.match(email):
        return "邮箱格式不正确"
    if len(email) > 254:
        return "邮箱过长"
    return None


def client_ip(request):
    """只取可信代理注入的那一跳，拿不到就退回 TCP 对端地址。"""
    peer = request.client.host if request.client else "unknown"
    if TRUSTED_PROXY_HOPS <= 0:
        return peer
    forwarded = request.headers.get("x-forwarded-for", "")
    hops = [h.strip() for h in forwarded.split(",") if h.strip()]
    if not hops:
        return peer
    # 右侧是离本机最近的代理；跳过我们自己的 N 跳，取客户端那一跳
    index = len(hops) - TRUSTED_PROXY_HOPS
    return hops[max(0, index - 1)] if index >= 1 else hops[0]


def make_token(user_id, email):
    now = datetime.now(timezone.utc)
    return jwt.encode({"sub": str(user_id), "email": email, "iat": now,
                       "exp": now + timedelta(days=SESSION_DAYS)},
                      JWT_SECRET, algorithm=JWT_ALG)


def read_token(token):
    try:
        return jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALG])
    except jwt.PyJWTError:
        return None


def set_cookie(response, token):
    response.set_cookie(COOKIE_NAME, token, httponly=True, samesite="lax",
                        secure=COOKIE_SECURE, max_age=SESSION_DAYS * 86400, path="/")


def clear_cookie(response):
    response.delete_cookie(COOKIE_NAME, path="/")


def new_invite_code():
    return secrets.token_urlsafe(9)


# ---------------- 防爆破 ----------------
def record_attempt(conn, ip, email, ok):
    with conn.transaction():
        conn.execute("INSERT INTO login_attempts (ip, email, ok) VALUES (%s, %s, %s)",
                     (ip, email, ok))


def lockout_remaining(conn, ip, email):
    """返回 (是否锁定, 提示文案)。IP 与邮箱分别计数，任一超限即拒绝。"""
    row = conn.execute(
        """SELECT
             (SELECT count(*) FROM login_attempts
               WHERE ip = %s AND NOT ok AND at > now() - make_interval(mins => %s)) AS ip_fails,
             (SELECT count(*) FROM login_attempts
               WHERE lower(email) = lower(%s) AND NOT ok
                 AND at > now() - make_interval(mins => %s)) AS email_fails""",
        (ip, IP_WINDOW_MIN, email or "", EMAIL_WINDOW_MIN)).fetchone()
    if IP_MAX_FAILS > 0 and row["ip_fails"] >= IP_MAX_FAILS:
        return True, "该来源失败次数过多，请 %d 分钟后再试" % IP_WINDOW_MIN
    if row["email_fails"] >= EMAIL_MAX_FAILS:
        return True, "该账号失败次数过多，请 %d 分钟后再试" % EMAIL_WINDOW_MIN
    return False, None
