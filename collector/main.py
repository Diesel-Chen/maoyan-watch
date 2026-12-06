# -*- coding: utf-8 -*-
"""常驻采集进程。容器 restart: unless-stopped 负责拉起，不再依赖 launchd KeepAlive。

只发放票/片单变更消息；启动、心跳、异常都不进群，只写日志和 fetch_log 表。
"""
import os
import signal
import sys
import time

from core import config, maoyan, notify, sstm, store
from core.budget import Scheduler, TokenBucket, current_tier
from core.maoyan import now_bj

from . import pipeline

_stop = False


def _handle_stop(signum, frame):            # noqa: ARG001
    global _stop
    _stop = True


def log(msg):
    print("[%s] %s" % (now_bj().strftime("%m-%d %H:%M:%S CST"), msg), flush=True)


def seed_channels_from_env(conn):
    """首次启动时把环境变量里的渠道写进库，之后一律以库为准。

    这样从「环境变量配置」迁到「网页配置」不会丢掉已有的飞书/钉钉配置，
    也不会在每次重启时覆盖用户在网页上做的修改。
    """
    if store.active_channels(conn) or conn.execute(
            "SELECT 1 FROM notify_channels LIMIT 1").fetchone():
        return 0
    seeds = []
    if config.FEISHU_WEBHOOK:
        seeds.append(("feishu", "飞书机器人", {"webhook": config.FEISHU_WEBHOOK}))
    if config.DINGTALK_WEBHOOK and config.DINGTALK_SECRET:
        seeds.append(("dingtalk", "钉钉机器人",
                      {"webhook": config.DINGTALK_WEBHOOK, "secret": config.DINGTALK_SECRET}))
    for kind, name, cfg in seeds:
        store.create_channel(conn, kind, name, cfg)
    return len(seeds)


def fetch_one(cinema):
    """按 provider 取数据。返回 (原始数据, 处理函数)。"""
    if cinema["provider"] == maoyan.NAME:
        return maoyan.fetch(cinema["id"]), pipeline.process_maoyan
    if cinema["provider"] == sstm.NAME:
        return sstm.catalog(cinema["id"]), pipeline.process_sstm
    raise ValueError("未知 provider %r" % cinema["provider"])


def main(max_rounds=None, sleep=time.sleep):
    signal.signal(signal.SIGTERM, _handle_stop)
    signal.signal(signal.SIGINT, _handle_stop)

    cinemas = config.load_cinemas()
    conn = store.connect()
    seeded = seed_channels_from_env(conn)
    if seeded:
        log("已从环境变量播种 %d 个通知渠道（之后在网页上管理）" % seeded)
    log("启动：%d 家影院｜全局上限 %.2f req/s（burst %d）"
        % (len(cinemas), config.GLOBAL_MAX_RPS, config.GLOBAL_BURST))
    for c in cinemas:
        log("  P%d %-7s %-7s %s" % (c.get("priority", 1), c["provider"], c["id"], c["name"]))

    bucket = TokenBucket(config.GLOBAL_MAX_RPS, config.GLOBAL_BURST)
    sched = Scheduler(cinemas)
    degraded_until = 0.0
    fails = 0
    rounds = 0
    last_tier = None

    while not _stop and (max_rounds is None or rounds < max_rounds):
        rounds += 1
        # 每轮重放一次影院清单：4 条幂等 upsert，开销可忽略，但能自愈
        # 「cinemas 行丢失 → shows 查询 JOIN 不到 → 前端空白」这类状态漂移。
        store.sync_cinemas(conn, cinemas)
        tier = current_tier(now_bj(), degraded_until)
        if tier[0] != last_tier:
            log("档位 %s（%d±%ds，按优先级倍率缩放）" % tier)
            last_tier = tier[0]

        channels = store.active_channels(conn)   # 网页上改完即时生效，无需重启
        for cinema in sched.due(tier):
            if _stop:
                break
            bucket.take()                      # 没预算就等，这是唯一的出口闸
            started = time.monotonic()
            try:
                data, handler = fetch_one(cinema)
                handler(conn, cinema, data, channels, sink=print)
                elapsed = int((time.monotonic() - started) * 1000)
                store.log_fetch(conn, cinema["provider"], cinema["id"], True,
                                tier[0], None, elapsed)
                fails = 0
            except maoyan.Blocked as exc:
                degraded_until = time.time() + config.DEGRADE_SECONDS
                log("⚠️ 疑似风控 @%s: %s → 全局熔断降级 %d 分钟"
                    % (cinema["name"], exc, config.DEGRADE_SECONDS // 60))
                store.log_fetch(conn, cinema["provider"], cinema["id"], False,
                                tier[0], "blocked: %s" % exc, None)
            except Exception as exc:           # noqa: BLE001
                fails += 1
                log("抓取或处理错误(%d) @%s: %s" % (fails, cinema["name"], exc))
                store.log_fetch(conn, cinema["provider"], cinema["id"], False,
                                tier[0], "%s: %s" % (type(exc).__name__, exc), None)
            finally:
                sched.mark_done(cinema, tier)

        try:
            pipeline.flush(conn, channels, notify.send)
        except OSError as exc:
            log(str(exc))

        if fails >= config.FAIL_ALERT_AFTER:
            backoff = min(600, 60 * fails)
            log("连续失败 %d 次，退避 %ds" % (fails, backoff))
            sleep(backoff)
        else:
            sleep(sched.sleep_hint(tier))

    log("已停止")
    conn.close()
    return rounds


if __name__ == "__main__":
    try:
        sys.exit(0 if main() else 0)
    except KeyboardInterrupt:
        sys.exit(0)
