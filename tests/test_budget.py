# -*- coding: utf-8 -*-
import random
from datetime import datetime

from core import config
from core.budget import Scheduler, TokenBucket, current_tier
from core.config import BJ


class FakeClock:
    """sleep 推进时钟，使等待时长可确定性断言。"""

    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, seconds):
        self.t += seconds


def test_tier_windows():
    for hour, want in [(11, "冲刺"), (14, "冲刺"), (21, "冲刺"),
                       (9, "常规"), (18, "常规"), (3, "夜间"), (0, "夜间")]:
        assert current_tier(datetime(2026, 12, 5, hour, 0, tzinfo=BJ))[0] == want


def test_tier_degrade_overrides_window():
    noon = datetime(2026, 12, 5, 11, 30, tzinfo=BJ)
    assert current_tier(noon)[0] == "冲刺"
    got = current_tier(noon, degraded_until=100.0, clock=lambda: 50.0)
    assert got[0] == "降级" and got[1:] == config.DEGRADE


def test_bucket_allows_burst_then_throttles():
    c = FakeClock()
    b = TokenBucket(rate=2.0, burst=3, clock=c)
    assert sum(b.take(timeout=0, sleep=c.sleep) for _ in range(3)) == 3
    assert not b.take(timeout=0, sleep=c.sleep)
    start = c.t
    assert b.take(timeout=None, sleep=c.sleep)
    assert abs((c.t - start) - 0.5) < 1e-6          # rate=2 → 0.5s 补一个


def test_bucket_refills_over_time():
    c = FakeClock()
    b = TokenBucket(rate=1.0, burst=5, clock=c)
    for _ in range(5):
        b.take(timeout=0, sleep=c.sleep)
    c.t += 3.0
    assert sum(b.take(timeout=0, sleep=c.sleep) for _ in range(4)) == 3   # 只补了 3 个


def test_bucket_never_exceeds_capacity():
    c = FakeClock()
    b = TokenBucket(rate=10.0, burst=2, clock=c)
    c.t += 10_000
    assert b.tokens == 2.0


def test_production_rate_bounds_three_cinemas():
    """三家影院在冲刺档的真实请求量必须低于全局上限。"""
    per_hour = 0
    tier = ("冲刺",) + config.SPRINT
    sched = Scheduler(config.load_cinemas(), clock=lambda: 0.0,
                      rng=random.Random(0))
    for cinema in sched.cinemas:
        per_hour += 3600.0 / sched.interval(cinema, tier)
    assert per_hour / 3600.0 < config.GLOBAL_MAX_RPS, per_hour


def test_scheduler_staggers_initial_fire_times():
    sched = Scheduler(config.load_cinemas(), clock=lambda: 0.0)
    firsts = sorted(sched._next.values())
    assert firsts[0] == 0.0
    assert len(set(firsts)) == len(firsts), "初始时间点必须错开，否则第一轮必然拥塞"


def test_priority_scales_interval():
    cinemas = [{"provider": "p", "id": "a", "priority": 0},
               {"provider": "p", "id": "b", "priority": 1},
               {"provider": "p", "id": "c", "priority": 2}]
    sched = Scheduler(cinemas, clock=lambda: 0.0, rng=random.Random(1))
    tier = ("冲刺", 20, 0)
    got = [sched.interval(c, tier) for c in cinemas]
    assert got[0] < got[1] < got[2]
    assert abs(got[0] - 20) < 1e-6


def test_due_orders_by_priority_and_marks_done():
    clock = FakeClock()
    cinemas = [{"provider": "p", "id": "low", "priority": 2},
               {"provider": "p", "id": "high", "priority": 0}]
    sched = Scheduler(cinemas, clock=clock, rng=random.Random(2))
    clock.t = 10_000
    assert [c["id"] for c in sched.due(("冲刺", 20, 0))] == ["high", "low"]
    sched.mark_done(cinemas[1], ("冲刺", 20, 0))
    assert [c["id"] for c in sched.due(("冲刺", 20, 0))] == ["low"]
