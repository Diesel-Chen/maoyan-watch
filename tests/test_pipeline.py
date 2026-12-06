# -*- coding: utf-8 -*-
"""集成测试：跑在真 Postgres 上。没有 DATABASE_URL 就跳过。"""
import os

import pytest

from collector import pipeline
from core import store

pytestmark = pytest.mark.skipif(not os.environ.get("DATABASE_URL"),
                                reason="需要 DATABASE_URL 指向测试库")

# 渠道现在是 notify_channels 的行，不再是名字元组
FEISHU = {"id": 1, "kind": "feishu", "name": "测试飞书", "config": {"webhook": "https://x"}}
DINGTALK = {"id": 2, "kind": "dingtalk", "name": "测试钉钉",
            "config": {"webhook": "https://y", "secret": "s"}}
CHANNELS = (FEISHU, DINGTALK)
MAOYAN = {"provider": "maoyan", "id": "T1", "name": "测试影城",
          "hall_filter": "IMAX", "priority": 0, "url": "https://example.invalid/c"}
SSTM = {"provider": "sstm", "id": "T8", "name": "测试科技馆 巨幕",
        "hall_filter": "", "priority": 2, "url": None}

@pytest.fixture()
def conn(reset_db):
    c = store.connect(os.environ["DATABASE_URL"])
    reset_db(c)                      # 内含「必须是 _test 库」的护栏
    store.sync_cinemas(c, [MAOYAN, SSTM])
    for ch in CHANNELS:
        store.create_channel(c, ch["kind"], ch["name"], ch["config"])
    yield c
    c.close()


def snapshot(*movies):
    return {"showData": {"movies": list(movies)}}


def movie(mid="1", name="测试电影", days=("2099-01-02",),
          hall="IMAX 激光厅", times=("19:40",)):
    return {"id": mid, "nm": name, "shows": [{"plist": [
        {"dt": d, "tm": t, "th": hall, "tp": "2D"} for d in days for t in times]}]}


def no_release(_mid):
    return (None, None, "unknown")


def run_maoyan(conn, *movies):
    return pipeline.process_maoyan(conn, MAOYAN, snapshot(*movies), CHANNELS,
                                   sink=lambda *a: None, fetch_release=no_release)


def pending_count(conn):
    return len(store.pending(conn))


def test_baseline_does_not_notify_and_restart_is_idempotent(conn):
    assert run_maoyan(conn, movie(), movie("2", "另一部")) == 0
    assert pending_count(conn) == 0
    assert run_maoyan(conn, movie(), movie("2", "另一部")) == 0   # 重启不补发
    assert conn.execute("SELECT count(*) AS n FROM shows").fetchone()["n"] == 2


def test_new_show_after_baseline_queues_one_row_per_channel(conn):
    run_maoyan(conn, movie())
    assert run_maoyan(conn, movie(), movie("2", "新片")) == len(CHANNELS)
    rows = store.pending(conn)
    assert {r["channel"] for r in rows} == {"feishu", "dingtalk"}
    assert {r["channel_id"] for r in rows} == {1, 2}
    # 同一份结构化内容渲染两个渠道
    assert len({r["text"] for r in rows}) == 1
    assert all(r["payload"] and r["payload"]["kind"] == "showtime" for r in rows)


def test_duplicate_shows_do_not_requeue(conn):
    run_maoyan(conn, movie())
    run_maoyan(conn, movie(days=("2099-01-03",)))
    before = pending_count(conn)
    run_maoyan(conn, movie(days=("2099-01-03",)))      # 同样的场次再来一次
    assert pending_count(conn) == before


def test_batches_split_above_ten_shows(conn):
    run_maoyan(conn, movie())
    times = tuple("%02d:00" % h for h in range(9, 23))      # 14 场
    run_maoyan(conn, movie(days=("2099-01-05",), times=times))
    # 14 场 → 2 批 → 每批 2 个渠道
    assert pending_count(conn) == 2 * len(CHANNELS)


def test_failed_channel_retries_and_succeeded_one_does_not_resend(conn):
    run_maoyan(conn, movie())
    run_maoyan(conn, movie(days=("2099-01-06",)))
    sent = []

    def flaky(channel, text, payload):
        if channel["kind"] == "dingtalk":
            raise OSError("offline")
        sent.append(channel["kind"])

    with pytest.raises(OSError):
        pipeline.flush(conn, CHANNELS, flaky, sink=lambda *a: None)
    assert sent == ["feishu"]
    assert pending_count(conn) == 1                     # 只剩失败那条

    ok = []
    pipeline.flush(conn, CHANNELS, lambda c, t, p: ok.append(c["kind"]), sink=lambda *a: None)
    assert ok == ["dingtalk"]                           # 已成功的不重发
    assert pending_count(conn) == 0


def test_flush_renders_the_right_card_per_channel(conn):
    run_maoyan(conn, movie())
    run_maoyan(conn, movie(days=("2099-01-07",)))
    from core import render as R
    seen = {}
    pipeline.flush(conn, CHANNELS, lambda c, t, p: seen.__setitem__(c["kind"], p),
                   sink=lambda *a: None)
    # 渲染已下沉到 notify.send；这里确认每个渠道都拿到了同一份结构化 payload
    assert seen["feishu"]["kind"] == "showtime"
    assert R.render_feishu_card(seen["feishu"])["msg_type"] == "interactive"
    assert R.render_dingtalk_card(seen["dingtalk"])["msgtype"] == "actionCard"
    subject, body = R.render_email(seen["feishu"])
    assert "《测试电影》" in subject and "测试影城" in subject
    assert not subject[0].isspace() and "｜" in subject   # 主题去掉了 emoji 前缀
    assert "新增 1 场" in body


def test_metadata_is_cached_for_a_day(conn):
    calls = []

    def counting(mid):
        calls.append(mid)
        return ("2099-01-01", "release", "pubDesc")

    pipeline.process_maoyan(conn, MAOYAN, snapshot(movie()), CHANNELS,
                            sink=lambda *a: None, fetch_release=counting)
    pipeline.process_maoyan(conn, MAOYAN, snapshot(movie()), CHANNELS,
                            sink=lambda *a: None, fetch_release=counting)
    assert calls == ["1"], calls


def test_metadata_failure_does_not_block_notification(conn):
    def boom(_mid):
        raise OSError("detail unavailable")

    pipeline.process_maoyan(conn, MAOYAN, snapshot(movie()), CHANNELS,
                            sink=lambda *a: None, fetch_release=boom)
    pipeline.process_maoyan(conn, MAOYAN, snapshot(movie(days=("2099-01-08",))),
                            CHANNELS, sink=lambda *a: None, fetch_release=boom)
    rows = store.pending(conn)
    assert rows and "上映日期暂未查到" in rows[0]["text"]


def test_invalid_payload_leaves_no_baseline(conn):
    with pytest.raises(ValueError):
        pipeline.process_maoyan(conn, MAOYAN, {"bad": True}, CHANNELS,
                                sink=lambda *a: None, fetch_release=no_release)
    assert not store.baseline_done(conn, "maoyan", "T1")
    assert conn.execute("SELECT count(*) AS n FROM shows").fetchone()["n"] == 0


# ---------------- 科技馆 ----------------
def catalog(*names):
    return [{"id": str(i), "name": n, "duration_min": 40 + i, "info": None, "cover": None}
            for i, n in enumerate(names, start=1)]


def run_sstm(conn, items):
    return pipeline.process_sstm(conn, SSTM, items, CHANNELS, sink=lambda *a: None)


def test_catalog_baseline_then_addition_and_removal(conn):
    assert run_sstm(conn, catalog("北极", "马到功成")) == 0        # 基线不发
    assert pending_count(conn) == 0

    assert run_sstm(conn, catalog("北极", "马到功成")) == 0        # 无变化不发
    assert run_sstm(conn, catalog("北极", "马到功成", "月球基地")) == len(CHANNELS)
    row = store.pending(conn)[0]
    assert row["kind"] == "catalog"
    assert [a["name"] for a in row["payload"]["added"]] == ["月球基地"]

    pipeline.flush(conn, CHANNELS, lambda *a: None, sink=lambda *a: None)
    assert run_sstm(conn, catalog("北极")) == len(CHANNELS)
    row = store.pending(conn)[0]
    assert {r["name"] for r in row["payload"]["removed"]} == {"马到功成", "月球基地"}


def test_catalog_removal_is_reversible(conn):
    run_sstm(conn, catalog("北极", "马到功成"))
    run_sstm(conn, catalog("北极"))                                # 马到功成 下架
    assert conn.execute(
        "SELECT removed_at FROM catalog_items WHERE id = '2'").fetchone()["removed_at"]
    pipeline.flush(conn, CHANNELS, lambda *a: None, sink=lambda *a: None)
    run_sstm(conn, catalog("北极", "马到功成"))                     # 重新上架
    assert conn.execute(
        "SELECT removed_at FROM catalog_items WHERE id = '2'").fetchone()["removed_at"] is None
    assert [a["name"] for a in store.pending(conn)[0]["payload"]["added"]] == ["马到功成"]


def test_providers_do_not_share_baseline_state(conn):
    run_maoyan(conn, movie())
    assert store.baseline_done(conn, "maoyan", "T1")
    assert not store.baseline_done(conn, "sstm", "T8")
