# -*- coding: utf-8 -*-
"""采集编排：抓取 → 解析 → 落库去重 → 入通知队列 → 投递。

两个 provider 语义不同，分别处理：
- maoyan：新增场次（有日期有时间）
- sstm：  片单变更（无场次无余票，见 docs/targets.md）
"""
from datetime import timedelta

from core import maoyan, render, sstm, store
from core.config import BJ
from core.maoyan import now_bj

BATCH = 10          # 同一影片同批新增场次合并上限，超出分条
METADATA_TTL = timedelta(days=1)


def log(msg, sink=print):
    sink("[%s] %s" % (now_bj().strftime("%m-%d %H:%M:%S CST"), msg))


# ---------------- 猫眼 ----------------
def refresh_metadata(conn, cinema, movies, stamp, fetch_release=maoyan.fetch_release, sink=print):
    """每片每天最多查一次上映日期，失败也记时间戳，避免反复打详情接口。"""
    provider, cid = cinema["provider"], cinema["id"]
    for mid in movies:
        row = store.get_movie(conn, provider, cid, mid)
        if row and row["checked_at"] and row["checked_at"] > stamp - METADATA_TTL:
            continue
        try:
            date, kind, source = fetch_release(mid)
        except Exception as exc:                                    # noqa: BLE001
            log("影片 %s 上映日期查询失败：%s" % (mid, type(exc).__name__), sink)
            date = row["release_date"] if row else None
            kind = row["release_kind"] if row else None
            source = row["release_source"] if row else None
        store.set_release(conn, provider, cid, mid, date, kind, source, stamp)


def process_maoyan(conn, cinema, data, channels, sink=print, fetch_release=maoyan.fetch_release):
    """返回本轮产生的通知条数。"""
    provider, cid = cinema["provider"], cinema["id"]
    movies = maoyan.extract(data, cinema.get("hall_filter") or "")   # 先校验再落任何状态
    stamp = now_bj()
    baseline = not store.baseline_done(conn, provider, cid)
    queued = 0
    with conn.transaction():
        # 必须先把影片行建出来，再查上映日期 —— set_release 是 UPDATE，
        # 行不存在就静默失效，checked_at 落不了库，于是每轮都重复查详情接口。
        firsts = {mid: store.upsert_movie(conn, provider, cid, mid, movie["name"], stamp)
                  for mid, movie in movies.items()}
        refresh_metadata(conn, cinema, movies, stamp, fetch_release, sink)
        for mid, movie in movies.items():
            first = firsts[mid]
            row = store.get_movie(conn, provider, cid, mid)
            fresh = []
            for _, show in sorted(movie["shows"].items()):
                if store.insert_show(conn, provider, cid, mid, show, stamp, baseline) \
                        and not baseline:
                    fresh.append(show)
            for start in range(0, len(fresh), BATCH):
                grouped = {}
                for show in fresh[start:start + BATCH]:
                    grouped.setdefault(show["day"], []).append(show)
                release = row["release_date"].isoformat() if row["release_date"] else None
                hit = render.build_hit(cinema, movie["name"], grouped, stamp,
                                       release, row["release_kind"], first)
                store.queue(conn, provider, cid, mid, "showtime", stamp,
                            render.render_text(hit), hit, channels)
                queued += len(channels)
            if fresh:
                log("《%s》@%s 新增 %d 场，已入队"
                    % (movie["name"], cinema["name"], len(fresh)), sink)
        if baseline:
            store.mark_baseline(conn, provider, cid, stamp)
    if baseline:
        log("%s 基线已建立：%d 部影片，不补发已有排片" % (cinema["name"], len(movies)), sink)
    return queued


# ---------------- 科技馆 ----------------
def process_sstm(conn, cinema, items, channels, sink=print):
    provider, cid = cinema["provider"], cinema["id"]
    stamp = now_bj()
    baseline = not store.baseline_done(conn, provider, cid)
    before = store.catalog_snapshot(conn, provider, cid)
    now_ids = {i["id"] for i in items}
    added = [i for i in items if i["id"] not in before]
    removed = [{"name": r["name"], "duration_min": r["duration_min"]}
               for rid, r in before.items() if rid not in now_ids]
    queued = 0
    with conn.transaction():
        for item in items:
            store.catalog_upsert(conn, provider, cid, item, stamp)
        store.catalog_mark_removed(conn, provider, cid, set(before) - now_ids, stamp)
        if baseline:
            store.mark_baseline(conn, provider, cid, stamp)
        elif added or removed:
            hit = render.build_catalog_change(cinema, added, removed, stamp)
            store.queue(conn, provider, cid, cid, "catalog", stamp,
                        render.render_text(hit), hit, channels)
            queued = len(channels)
            log("%s 片单变更：+%d / -%d，已入队"
                % (cinema["name"], len(added), len(removed)), sink)
    if baseline:
        log("%s 片单基线已建立：%d 部，不补发" % (cinema["name"], len(items)), sink)
    return queued


# ---------------- 投递 ----------------
def flush(conn, channels, send, sink=print):
    """逐条投递。某渠道失败只影响那一条，保留重试；已成功的不重发。

    渠道被停用时，属于它的队列原样留着 —— 重新启用后会补发，而不是丢掉。
    渠道被删除时 channel_id 变成 NULL，这些行投不出去，计入 orphan 统计供前端提示。
    """
    by_id = {c["id"]: c for c in channels}
    errors = set()
    for row in store.pending(conn):
        channel = by_id.get(row["channel_id"])
        if channel is None:
            continue                       # 渠道已停用或删除，不占用重试也不报错
        store.bump_attempt(conn, row["id"])
        try:
            send(channel, row["text"], row["payload"])
        except Exception as exc:                                    # noqa: BLE001
            errors.add(channel["name"])
            store.mark_channel_result(conn, channel["id"], False,
                                      "%s: %s" % (type(exc).__name__, exc))
            log("%s 投递失败：%s，保留队列待重试" % (channel["name"], type(exc).__name__), sink)
            continue
        store.mark_sent(conn, row["id"], now_bj())
        store.mark_channel_result(conn, channel["id"], True)
        log("%s 投递送达：批次 %s" % (channel["name"], row["id"]), sink)
    if errors:
        raise OSError("通知渠道未全部送达：" + ", ".join(sorted(errors)))
