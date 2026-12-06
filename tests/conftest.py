# -*- coding: utf-8 -*-
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("JWT_SECRET", "test-secret-not-a-real-key")
os.environ.setdefault("TRUSTED_PROXY_HOPS", "0")

# 集成测试会 TRUNCATE 整库。指错库就会清空正在运行的生产数据 —— 这事已经发生过一次。
# 所以这里设硬性护栏：库名必须以 _test 结尾，否则直接拒绝运行。
TABLES = ("outbox", "shows", "movies", "catalog_items", "fetch_log", "meta",
          "login_attempts", "invites", "users", "cinemas", "notify_channels")


def require_test_database(conn):
    name = conn.execute("SELECT current_database() AS d").fetchone()["d"]
    if not name.endswith("_test"):
        raise RuntimeError(
            "拒绝在库 %r 上跑集成测试：这些测试会 TRUNCATE 全部业务表。\n"
            "请把 DATABASE_URL 指向一个以 _test 结尾的库，例如 maoyan_test。" % name)
    return name


def truncate_all(conn):
    require_test_database(conn)
    with conn.transaction():
        conn.execute("TRUNCATE %s RESTART IDENTITY CASCADE" % ", ".join(TABLES))


import pytest  # noqa: E402


@pytest.fixture()
def reset_db():
    """以 fixture 形式注入，避免测试文件相对导入 conftest（pytest 下不可靠）。"""
    return truncate_all
