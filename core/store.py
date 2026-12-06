# -*- coding: utf-8 -*-
"""Postgres 访问层。只做数据库操作，业务编排在 collector。

去重依据是 shows 的主键 + ON CONFLICT DO NOTHING 的 rowcount —— 和原 SQLite 版
同一套思路：重启、接口抖动、seqNo 轮换都不会导致重复通知。
"""
import json

import psycopg
from psycopg.rows import dict_row

from . import config


def connect(url=None):
    """autocommit=True 是刻意的：psycopg3 下第一条 SELECT 会隐式开启事务，
    之后的 conn.transaction() 就退化成 SAVEPOINT，一旦上层抛异常（API 里的
    HTTPException、采集里的投递失败）整个事务被回滚，已写入的审计/队列状态会丢。
    开 autocommit 后，单条语句立即提交，conn.transaction() 才是真正的原子块。"""
    return psycopg.connect(url or config.DATABASE_URL, row_factory=dict_row,
                           autocommit=True)


# ---------------- 影院 ----------------
def sync_cinemas(conn, cinemas):
    """把配置里的影院同步进库，便于前端展示与按影院过滤。"""
    with conn.transaction():
        for c in cinemas:
            conn.execute(
                """INSERT INTO cinemas (provider, id, name, hall_filter, priority, enabled, url)
                   VALUES (%s, %s, %s, %s, %s, TRUE, %s)
                   ON CONFLICT (provider, id) DO UPDATE SET
                     name = EXCLUDED.name, hall_filter = EXCLUDED.hall_filter,
                     priority = EXCLUDED.priority, enabled = TRUE, url = EXCLUDED.url""",
                (c["provider"], c["id"], c["name"], c.get("hall_filter") or "",
                 c.get("priority", 1), c.get("url")))


# ---------------- 基线 ----------------
def _baseline_key(provider, cinema_id):
    return "baseline:%s:%s" % (provider, cinema_id)


def baseline_done(conn, provider, cinema_id):
    row = conn.execute("SELECT 1 FROM meta WHERE key = %s",
                       (_baseline_key(provider, cinema_id),)).fetchone()
    return row is not None


def mark_baseline(conn, provider, cinema_id, stamp):
    conn.execute("INSERT INTO meta (key, value) VALUES (%s, %s) ON CONFLICT (key) DO NOTHING",
                 (_baseline_key(provider, cinema_id), stamp.isoformat()))


# ---------------- 影片与场次 ----------------
def get_movie(conn, provider, cinema_id, movie_id):
    return conn.execute(
        "SELECT * FROM movies WHERE provider = %s AND cinema_id = %s AND id = %s",
        (provider, cinema_id, movie_id)).fetchone()


def upsert_movie(conn, provider, cinema_id, movie_id, name, stamp):
    """返回 True 表示本监控首次见到该影片。"""
    cur = conn.execute(
        """INSERT INTO movies (provider, cinema_id, id, name, first_seen)
           VALUES (%s, %s, %s, %s, %s) ON CONFLICT (provider, cinema_id, id) DO NOTHING""",
        (provider, cinema_id, movie_id, name, stamp))
    inserted = cur.rowcount == 1
    if not inserted:
        conn.execute(
            "UPDATE movies SET name = %s WHERE provider = %s AND cinema_id = %s AND id = %s",
            (name, provider, cinema_id, movie_id))
    return inserted


def set_release(conn, provider, cinema_id, movie_id, release_date, kind, source, checked_at):
    conn.execute(
        """UPDATE movies SET release_date = %s, release_kind = %s,
                             release_source = %s, checked_at = %s
           WHERE provider = %s AND cinema_id = %s AND id = %s""",
        (release_date, kind, source, checked_at, provider, cinema_id, movie_id))


def insert_show(conn, provider, cinema_id, movie_id, show, stamp, baseline):
    """返回 True 表示这是一个此前没见过的场次。"""
    cur = conn.execute(
        """INSERT INTO shows (provider, cinema_id, movie_id, day, start_time, hall,
                              version, first_seen, baseline)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
           ON CONFLICT (provider, cinema_id, movie_id, day, start_time, hall, version)
           DO NOTHING""",
        (provider, cinema_id, movie_id, show["day"], show["time"], show["hall"],
         show["version"], stamp, baseline))
    return cur.rowcount == 1


# ---------------- 科技馆片单 ----------------
def catalog_snapshot(conn, provider, cinema_id):
    rows = conn.execute(
        """SELECT * FROM catalog_items
           WHERE provider = %s AND cinema_id = %s AND removed_at IS NULL""",
        (provider, cinema_id)).fetchall()
    return {r["id"]: r for r in rows}


def catalog_upsert(conn, provider, cinema_id, item, stamp):
    """写入或刷新一条片单记录。「是否新增」由调用方基于 catalog_snapshot 做差集判断 ——
    放在 Python 里比用 ON CONFLICT 的 RETURNING 判断清晰得多，也好测。"""
    conn.execute(
        """INSERT INTO catalog_items (provider, cinema_id, id, name, duration_min,
                                      info, cover, first_seen, last_seen)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
           ON CONFLICT (provider, cinema_id, id) DO UPDATE SET
             name = EXCLUDED.name, duration_min = EXCLUDED.duration_min,
             info = EXCLUDED.info, cover = EXCLUDED.cover,
             last_seen = EXCLUDED.last_seen, removed_at = NULL""",
        (provider, cinema_id, item["id"], item["name"], item.get("duration_min"),
         item.get("info"), item.get("cover"), stamp, stamp))


def catalog_mark_removed(conn, provider, cinema_id, item_ids, stamp):
    if not item_ids:
        return
    conn.execute(
        """UPDATE catalog_items SET removed_at = %s
           WHERE provider = %s AND cinema_id = %s AND id = ANY(%s) AND removed_at IS NULL""",
        (stamp, provider, cinema_id, list(item_ids)))


# ---------------- 通知队列 ----------------
def queue(conn, provider, cinema_id, subject_id, kind, stamp, text, payload, channels):
    """channels 是 notify_channels 的行。每个渠道一行，分别确认送达。"""
    blob = json.dumps(payload, ensure_ascii=False)
    for channel in channels:
        conn.execute(
            """INSERT INTO outbox (provider, cinema_id, subject_id, kind,
                                   detected_at, text, payload, channel, channel_id)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            (provider, cinema_id, subject_id, kind, stamp, text, blob,
             channel["kind"], channel["id"]))


def pending(conn):
    return conn.execute(
        "SELECT * FROM outbox WHERE sent_at IS NULL ORDER BY id").fetchall()


def bump_attempt(conn, outbox_id):
    with conn.transaction():
        conn.execute("UPDATE outbox SET attempts = attempts + 1 WHERE id = %s", (outbox_id,))


def mark_sent(conn, outbox_id, stamp):
    with conn.transaction():
        conn.execute("UPDATE outbox SET sent_at = %s WHERE id = %s", (stamp, outbox_id))


# ---------------- 采集留痕 ----------------
def log_fetch(conn, provider, cinema_id, ok, tier=None, detail=None, duration_ms=None):
    with conn.transaction():
        conn.execute(
            """INSERT INTO fetch_log (provider, cinema_id, ok, tier, detail, duration_ms)
               VALUES (%s, %s, %s, %s, %s, %s)""",
            (provider, cinema_id, ok, tier, detail, duration_ms))


# ---------------- 通知渠道 ----------------
def active_channels(conn):
    return conn.execute(
        "SELECT * FROM notify_channels WHERE enabled ORDER BY id").fetchall()


def all_channels(conn):
    return conn.execute(
        """SELECT c.*,
                  (SELECT count(*) FROM outbox o
                    WHERE o.channel_id = c.id AND o.sent_at IS NOT NULL) AS sent_count,
                  (SELECT count(*) FROM outbox o
                    WHERE o.channel_id = c.id AND o.sent_at IS NULL) AS queued_count,
                  (SELECT max(o.sent_at) FROM outbox o
                    WHERE o.channel_id = c.id) AS last_sent_at
           FROM notify_channels c ORDER BY c.id""").fetchall()


def get_channel(conn, channel_id):
    return conn.execute("SELECT * FROM notify_channels WHERE id = %s",
                        (channel_id,)).fetchone()


def create_channel(conn, kind, name, config, enabled=True):
    with conn.transaction():
        return conn.execute(
            """INSERT INTO notify_channels (kind, name, enabled, config)
               VALUES (%s, %s, %s, %s) RETURNING *""",
            (kind, name, enabled, json.dumps(config, ensure_ascii=False))).fetchone()


def update_channel(conn, channel_id, name=None, enabled=None, config=None):
    sets, args = ["updated_at = now()"], []
    if name is not None:
        sets.append("name = %s")
        args.append(name)
    if enabled is not None:
        sets.append("enabled = %s")
        args.append(enabled)
    if config is not None:
        sets.append("config = %s")
        args.append(json.dumps(config, ensure_ascii=False))
    args.append(channel_id)
    with conn.transaction():
        return conn.execute(
            "UPDATE notify_channels SET %s WHERE id = %%s RETURNING *" % ", ".join(sets),
            args).fetchone()


def delete_channel(conn, channel_id):
    with conn.transaction():
        return conn.execute("DELETE FROM notify_channels WHERE id = %s",
                            (channel_id,)).rowcount


def mark_channel_result(conn, channel_id, ok, error=None):
    with conn.transaction():
        if ok:
            conn.execute("UPDATE notify_channels SET last_ok_at = now(), last_error = NULL "
                         "WHERE id = %s", (channel_id,))
        else:
            conn.execute("UPDATE notify_channels SET last_error = %s WHERE id = %s",
                         (error, channel_id))
