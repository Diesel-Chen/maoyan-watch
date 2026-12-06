# -*- coding: utf-8 -*-
"""读取侧 HTTP API。写入全部由 collector 负责，这里只读 + 认证。

没有 RBAC：任何登录用户看到的内容相同，也都能签发邀请码。这是明确的取舍
（先把功能做起来），不是遗漏。
"""
import os
from datetime import date, datetime

from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from pydantic import BaseModel, Field

from core import notify, store

from . import auth

# autocommit=True：见 core/store.connect 的说明 —— 否则登录失败审计会被
# HTTPException 触发的连接池回滚吞掉，防爆破直接失效。
_pool = ConnectionPool(os.environ.get("DATABASE_URL", ""), min_size=1, max_size=8,
                       kwargs={"row_factory": dict_row, "autocommit": True}, open=False)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if not auth.JWT_SECRET:
        raise RuntimeError("JWT_SECRET 未设置，拒绝启动")
    _pool.open()
    yield
    _pool.close()


app = FastAPI(title="maoyan-watch API", lifespan=lifespan,
              docs_url="/api/docs", openapi_url="/api/openapi.json")


def db():
    with _pool.connection() as conn:
        yield conn


def current_user(request: Request, conn=Depends(db)):
    token = request.cookies.get(auth.COOKIE_NAME)
    claims = auth.read_token(token) if token else None
    if not claims:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "未登录")
    row = conn.execute("SELECT id, email, display_name FROM users WHERE id = %s",
                       (int(claims["sub"]),)).fetchone()
    if not row:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "账号不存在")
    return row


def _jsonable(rows):
    out = []
    for row in rows:
        item = {}
        for k, v in row.items():
            item[k] = v.isoformat() if isinstance(v, (datetime, date)) else v
        out.append(item)
    return out


# ---------------- 认证 ----------------
class RegisterIn(BaseModel):
    email: str = Field(max_length=254)
    display_name: str = Field(min_length=1, max_length=40)
    password: str = Field(max_length=200)
    invite_code: str = Field(default="", max_length=64)


class LoginIn(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=200)


@app.post("/api/auth/register")
def register(body: RegisterIn, response: Response, conn=Depends(db)):
    problem = auth.email_problem(body.email) or auth.password_problem(body.password)
    if problem:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, problem)

    invite = None
    if auth.INVITE_REQUIRED:
        if not body.invite_code:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "需要邀请码")
        invite = conn.execute(
            """SELECT * FROM invites WHERE code = %s AND used_by IS NULL
                 AND (expires_at IS NULL OR expires_at > now())""",
            (body.invite_code,)).fetchone()
        if not invite:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "邀请码无效或已被使用")

    exists = conn.execute("SELECT 1 FROM users WHERE lower(email) = lower(%s)",
                          (body.email,)).fetchone()
    if exists:
        raise HTTPException(status.HTTP_409_CONFLICT, "该邮箱已注册")

    with conn.transaction():
        user = conn.execute(
            """INSERT INTO users (email, display_name, password_hash)
               VALUES (%s, %s, %s) RETURNING id, email, display_name""",
            (body.email, body.display_name.strip(),
             auth.hash_password(body.password))).fetchone()
        if invite:
            conn.execute("UPDATE invites SET used_by = %s, used_at = now() WHERE code = %s",
                         (user["id"], invite["code"]))
    auth.set_cookie(response, auth.make_token(user["id"], user["email"]))
    return {"user": user}


@app.post("/api/auth/login")
def login(body: LoginIn, request: Request, response: Response, conn=Depends(db)):
    ip = auth.client_ip(request)
    locked, msg = auth.lockout_remaining(conn, ip, body.email)
    if locked:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, msg)

    row = conn.execute("SELECT * FROM users WHERE lower(email) = lower(%s)",
                       (body.email,)).fetchone()
    ok = bool(row) and auth.verify_password(row["password_hash"], body.password)
    auth.record_attempt(conn, ip, body.email, ok)
    if not ok:
        # 不区分「邮箱不存在」与「密码错误」，避免账号枚举
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "邮箱或密码不正确")

    with conn.transaction():
        conn.execute("UPDATE users SET last_login_at = now() WHERE id = %s", (row["id"],))
    auth.set_cookie(response, auth.make_token(row["id"], row["email"]))
    return {"user": {"id": row["id"], "email": row["email"],
                     "display_name": row["display_name"]}}


@app.post("/api/auth/logout")
def logout(response: Response):
    auth.clear_cookie(response)
    return {"ok": True}


@app.get("/api/auth/me")
def me(user=Depends(current_user)):
    return {"user": user}


@app.get("/api/auth/config")
def auth_config():
    """前端用来决定注册表单是否显示邀请码字段。"""
    return {"invite_required": auth.INVITE_REQUIRED}


class InviteIn(BaseModel):
    note: str = Field(default="", max_length=120)
    days: int = Field(default=14, ge=1, le=365)


@app.post("/api/invites")
def create_invite(body: InviteIn, conn=Depends(db), user=Depends(current_user)):
    code = auth.new_invite_code()
    with conn.transaction():
        conn.execute(
            """INSERT INTO invites (code, note, expires_at)
               VALUES (%s, %s, now() + make_interval(days => %s))""",
            (code, body.note or None, body.days))
    return {"code": code, "expires_in_days": body.days}


@app.get("/api/invites")
def list_invites(conn=Depends(db), user=Depends(current_user)):
    rows = conn.execute(
        """SELECT i.code, i.note, i.created_at, i.expires_at, i.used_at, u.email AS used_by
           FROM invites i LEFT JOIN users u ON u.id = i.used_by
           ORDER BY i.created_at DESC LIMIT 100""").fetchall()
    return {"invites": _jsonable(rows)}


# ---------------- 数据读取 ----------------
@app.get("/api/health")
def health(conn=Depends(db)):
    """无需登录：给 Caddy / 看板探活用，只暴露聚合状态不暴露业务数据。"""
    row = conn.execute(
        """SELECT count(*) FILTER (WHERE ok) AS ok,
                  count(*) FILTER (WHERE NOT ok) AS failed,
                  max(at) AS last_at
           FROM fetch_log WHERE at > now() - interval '1 hour'""").fetchone()
    return {"status": "ok", "last_hour": _jsonable([row])[0]}


@app.get("/api/cinemas")
def cinemas(conn=Depends(db), user=Depends(current_user)):
    rows = conn.execute(
        """SELECT c.*, 
                  (SELECT count(*) FROM shows s
                    WHERE s.provider = c.provider AND s.cinema_id = c.id) AS show_count,
                  (SELECT count(*) FROM movies m
                    WHERE m.provider = c.provider AND m.cinema_id = c.id) AS movie_count
           FROM cinemas c ORDER BY c.priority, c.provider, c.id""").fetchall()
    return {"cinemas": _jsonable(rows)}


@app.get("/api/shows")
def shows(conn=Depends(db), user=Depends(current_user), cinema_id: str = "",
          movie: str = "", day_from: str = "", day_to: str = "",
          new_only: bool = False, limit: int = 200, offset: int = 0):
    limit = max(1, min(limit, 1000))
    where, args = ["TRUE"], []
    if cinema_id:
        where.append("s.cinema_id = %s")
        args.append(cinema_id)
    if movie:
        where.append("m.name ILIKE %s")
        args.append("%" + movie + "%")
    if day_from:
        where.append("s.day >= %s")
        args.append(day_from)
    if day_to:
        where.append("s.day <= %s")
        args.append(day_to)
    if new_only:
        where.append("NOT s.baseline")
    sql = """SELECT s.provider, s.cinema_id, c.name AS cinema_name, s.movie_id,
                    m.name AS movie_name, m.release_date, m.release_kind,
                    s.day, s.start_time, s.hall, s.version, s.first_seen, s.baseline
             FROM shows s
             JOIN movies m ON m.provider = s.provider AND m.cinema_id = s.cinema_id
                          AND m.id = s.movie_id
             JOIN cinemas c ON c.provider = s.provider AND c.id = s.cinema_id
             WHERE """ + " AND ".join(where) + """
             ORDER BY s.day, s.start_time, c.name
             LIMIT %s OFFSET %s"""
    rows = conn.execute(sql, args + [limit, offset]).fetchall()
    total = conn.execute(
        """SELECT count(*) AS n FROM shows s
           JOIN movies m ON m.provider = s.provider AND m.cinema_id = s.cinema_id
                        AND m.id = s.movie_id
           WHERE """ + " AND ".join(where), args).fetchone()["n"]
    return {"shows": _jsonable(rows), "total": total, "limit": limit, "offset": offset}


@app.get("/api/movies")
def movies(conn=Depends(db), user=Depends(current_user), cinema_id: str = ""):
    where, args = ["TRUE"], []
    if cinema_id:
        where.append("m.cinema_id = %s")
        args.append(cinema_id)
    rows = conn.execute(
        """SELECT m.*, c.name AS cinema_name,
                  (SELECT count(*) FROM shows s WHERE s.provider = m.provider
                    AND s.cinema_id = m.cinema_id AND s.movie_id = m.id) AS show_count
           FROM movies m JOIN cinemas c ON c.provider = m.provider AND c.id = m.cinema_id
           WHERE """ + " AND ".join(where) + """
           ORDER BY m.first_seen DESC""", args).fetchall()
    return {"movies": _jsonable(rows)}


@app.get("/api/catalog")
def catalog(conn=Depends(db), user=Depends(current_user)):
    """科技馆片单。和 shows 分开 —— 它没有场次时间，是不同语义。"""
    rows = conn.execute(
        """SELECT ci.*, c.name AS cinema_name FROM catalog_items ci
           JOIN cinemas c ON c.provider = ci.provider AND c.id = ci.cinema_id
           ORDER BY ci.removed_at NULLS FIRST, ci.first_seen DESC""").fetchall()
    return {"items": _jsonable(rows)}


# ---------------- 通知渠道 ----------------
class ChannelIn(BaseModel):
    kind: str = Field(max_length=16)
    name: str = Field(min_length=1, max_length=40)
    enabled: bool = True
    config: dict = Field(default_factory=dict)


class ChannelPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=40)
    enabled: bool | None = None
    config: dict | None = None


def _channel_out(row):
    item = _jsonable([row])[0]
    item["config"] = notify.public_config(row["kind"], row["config"])
    return item


@app.get("/api/channels")
def list_channels(conn=Depends(db), user=Depends(current_user)):
    """配置里的敏感字段一律脱敏返回，前端永远拿不到明文。"""
    return {"channels": [_channel_out(r) for r in store.all_channels(conn)],
            "kinds": sorted(notify.SPECS)}


@app.post("/api/channels")
def create_channel(body: ChannelIn, conn=Depends(db), user=Depends(current_user)):
    problem = notify.validate(body.kind, body.config)
    if problem:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, problem)
    exists = conn.execute("SELECT 1 FROM notify_channels WHERE lower(name) = lower(%s)",
                          (body.name,)).fetchone()
    if exists:
        raise HTTPException(status.HTTP_409_CONFLICT, "渠道名已存在")
    row = store.create_channel(conn, body.kind, body.name.strip(), body.config, body.enabled)
    return {"channel": _channel_out(row)}


@app.patch("/api/channels/{channel_id}")
def patch_channel(channel_id: int, body: ChannelPatch,
                  conn=Depends(db), user=Depends(current_user)):
    row = store.get_channel(conn, channel_id)
    if not row:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "渠道不存在")
    config = None
    if body.config is not None:
        # 前端拿到的是脱敏值，留空或带掩码就沿用旧值，避免把密钥覆盖成掩码
        config = notify.merge_secrets(row["kind"], row["config"], body.config)
        problem = notify.validate(row["kind"], config)
        if problem:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, problem)
    if body.name:
        dup = conn.execute(
            "SELECT 1 FROM notify_channels WHERE lower(name) = lower(%s) AND id <> %s",
            (body.name, channel_id)).fetchone()
        if dup:
            raise HTTPException(status.HTTP_409_CONFLICT, "渠道名已存在")
    updated = store.update_channel(conn, channel_id,
                                   name=body.name.strip() if body.name else None,
                                   enabled=body.enabled, config=config)
    return {"channel": _channel_out(updated)}


@app.delete("/api/channels/{channel_id}")
def remove_channel(channel_id: int, conn=Depends(db), user=Depends(current_user)):
    if not store.delete_channel(conn, channel_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "渠道不存在")
    return {"ok": True}


@app.post("/api/channels/{channel_id}/test")
def test_channel(channel_id: int, conn=Depends(db), user=Depends(current_user)):
    """发一条真实的测试消息 —— 配置对不对只有发出去才算数。"""
    row = store.get_channel(conn, channel_id)
    if not row:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "渠道不存在")
    text = ("【IMAX 排片监控】渠道连通性测试\n\n"
            "渠道：%s（%s）\n由 %s 手动触发，收到即说明配置可用。"
            % (row["name"], row["kind"], user["display_name"]))
    try:
        notify.send(row, text, None)
    except Exception as exc:                                    # noqa: BLE001
        store.mark_channel_result(conn, channel_id, False,
                                  "%s: %s" % (type(exc).__name__, exc))
        raise HTTPException(status.HTTP_502_BAD_GATEWAY,
                            "发送失败：%s" % exc) from exc
    store.mark_channel_result(conn, channel_id, True)
    return {"ok": True}


@app.get("/api/notifications")
def notifications(conn=Depends(db), user=Depends(current_user), limit: int = 100):
    limit = max(1, min(limit, 500))
    rows = conn.execute(
        """SELECT o.id, o.provider, o.cinema_id, c.name AS cinema_name, o.kind,
                  o.channel, o.channel_id, ch.name AS channel_name,
                  o.detected_at, o.sent_at, o.attempts, o.text
           FROM outbox o
           LEFT JOIN cinemas c ON c.provider = o.provider AND c.id = o.cinema_id
           LEFT JOIN notify_channels ch ON ch.id = o.channel_id
           ORDER BY o.id DESC LIMIT %s""", (limit,)).fetchall()
    return {"notifications": _jsonable(rows)}


@app.get("/api/fetch-log")
def fetch_log(conn=Depends(db), user=Depends(current_user), limit: int = 100):
    limit = max(1, min(limit, 500))
    rows = conn.execute(
        """SELECT f.*, c.name AS cinema_name FROM fetch_log f
           LEFT JOIN cinemas c ON c.provider = f.provider AND c.id = f.cinema_id
           ORDER BY f.id DESC LIMIT %s""", (limit,)).fetchall()
    return {"entries": _jsonable(rows)}


@app.get("/api/stats")
def stats(conn=Depends(db), user=Depends(current_user)):
    row = conn.execute(
        """SELECT (SELECT count(*) FROM cinemas WHERE enabled) AS cinemas,
                  (SELECT count(*) FROM movies) AS movies,
                  (SELECT count(*) FROM shows) AS shows,
                  (SELECT count(*) FROM shows WHERE NOT baseline) AS new_shows,
                  (SELECT count(*) FROM catalog_items WHERE removed_at IS NULL) AS catalog_items,
                  (SELECT count(*) FROM outbox WHERE sent_at IS NOT NULL) AS sent,
                  (SELECT count(*) FROM outbox WHERE sent_at IS NULL) AS queued,
                  (SELECT count(*) FROM outbox WHERE sent_at IS NULL
                     AND channel_id IS NULL) AS orphaned,
                  (SELECT count(*) FROM notify_channels WHERE enabled) AS channels,
                  (SELECT max(day) FROM shows) AS last_sellable_day""").fetchone()
    return {"stats": _jsonable([row])[0]}


@app.exception_handler(HTTPException)
def _http_error(request: Request, exc: HTTPException):   # noqa: ARG001
    return JSONResponse({"error": exc.detail}, status_code=exc.status_code)
