# -*- coding: utf-8 -*-
"""管理命令。解决冷启动：注册要邀请码、签发邀请码要先登录，第一个用户进不来。

用法（在 api 容器里跑）：
  docker compose exec api python -m api.cli invite --note "给我自己"
  docker compose exec api python -m api.cli adduser a@b.co 昵称
  docker compose exec api python -m api.cli passwd a@b.co
  docker compose exec api python -m api.cli users
"""
import argparse
import getpass
import os
import sys

from core import store

from . import auth


def _conn():
    url = os.environ.get("DATABASE_URL")
    if not url:
        sys.exit("DATABASE_URL 未设置")
    return store.connect(url)


def cmd_invite(args):
    code = auth.new_invite_code()
    with _conn() as conn:
        with conn.transaction():
            conn.execute(
                """INSERT INTO invites (code, note, expires_at)
                   VALUES (%s, %s, now() + make_interval(days => %s))""",
                (code, args.note or None, args.days))
    print("邀请码：%s（%d 天内有效）" % (code, args.days))


def _read_password(args):
    raw = args.password or os.environ.get("NEW_PASSWORD") or ""
    if not raw and sys.stdin.isatty():
        raw = getpass.getpass("新密码：")
    problem = auth.password_problem(raw)
    if problem:
        sys.exit("密码不合格：%s" % problem)
    return raw


def cmd_adduser(args):
    problem = auth.email_problem(args.email)
    if problem:
        sys.exit(problem)
    raw = _read_password(args)
    with _conn() as conn:
        exists = conn.execute("SELECT 1 FROM users WHERE lower(email) = lower(%s)",
                              (args.email,)).fetchone()
        if exists:
            sys.exit("该邮箱已存在")
        with conn.transaction():
            row = conn.execute(
                """INSERT INTO users (email, display_name, password_hash)
                   VALUES (%s, %s, %s) RETURNING id""",
                (args.email, args.name, auth.hash_password(raw))).fetchone()
    print("已创建用户 #%d %s" % (row["id"], args.email))


def cmd_passwd(args):
    raw = _read_password(args)
    with _conn() as conn:
        with conn.transaction():
            cur = conn.execute(
                "UPDATE users SET password_hash = %s WHERE lower(email) = lower(%s)",
                (auth.hash_password(raw), args.email))
        if cur.rowcount == 0:
            sys.exit("没有这个邮箱")
    print("已重置 %s 的密码" % args.email)


def cmd_users(_args):
    with _conn() as conn:
        rows = conn.execute(
            "SELECT id, email, display_name, created_at, last_login_at "
            "FROM users ORDER BY id").fetchall()
    if not rows:
        print("（还没有用户）")
    for r in rows:
        print("#%-3d %-28s %-12s 注册 %s  最近登录 %s"
              % (r["id"], r["email"], r["display_name"],
                 r["created_at"].strftime("%Y-%m-%d"),
                 r["last_login_at"].strftime("%Y-%m-%d %H:%M") if r["last_login_at"] else "—"))


def main(argv=None):
    p = argparse.ArgumentParser(prog="api.cli", description="maoyan-watch 管理命令")
    sub = p.add_subparsers(dest="cmd", required=True)

    inv = sub.add_parser("invite", help="签发邀请码")
    inv.add_argument("--note", default="")
    inv.add_argument("--days", type=int, default=14)
    inv.set_defaults(func=cmd_invite)

    add = sub.add_parser("adduser", help="直接建用户（绕过邀请码，用于冷启动）")
    add.add_argument("email")
    add.add_argument("name")
    add.add_argument("--password", help="省略则从 NEW_PASSWORD 环境变量或交互读取")
    add.set_defaults(func=cmd_adduser)

    pw = sub.add_parser("passwd", help="重置密码")
    pw.add_argument("email")
    pw.add_argument("--password")
    pw.set_defaults(func=cmd_passwd)

    sub.add_parser("users", help="列出用户").set_defaults(func=cmd_users)

    args = p.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
