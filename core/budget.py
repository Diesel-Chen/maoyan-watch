# -*- coding: utf-8 -*-
"""全局请求预算 + 优先级错峰调度。

猫眼接口按影院查（cinemaDetail?cinemaId=），一次只能一个影院，所以影院数一多，
请求量就线性上涨 —— 单影院 20s 轮询是 180 次/小时，三家同频就是 540 次/小时。
触发风控是整个 IP 被封，所有影院一起瞎，所以这里设两道闸：

1. 令牌桶：全局 QPS 上限，所有影院共享，谁先到点谁拿
2. 优先级倍率：决定每个影院「到不到点」，P0 原速、P1 放慢、P2 很慢
"""
import random
import threading
import time

from . import config


def _in_window(hm, start, end):
    return start <= hm < end


def current_tier(now_bj, degraded_until=0.0, clock=time.time):
    """返回 (档位名, 间隔秒, 抖动秒)，全部按北京时间判断。"""
    if clock() < degraded_until:
        return ("降级",) + config.DEGRADE
    hm = "%02d:%02d" % (now_bj.hour, now_bj.minute)
    for s, e in config.SPRINT_WINDOWS:
        if _in_window(hm, s, e):
            return ("冲刺",) + config.SPRINT
    if _in_window(hm, *config.NIGHT_WINDOW):
        return ("夜间",) + config.NIGHT
    return ("常规",) + config.NORMAL


class TokenBucket:
    """线程安全的令牌桶。rate 是每秒补充量，capacity 是突发上限。"""

    def __init__(self, rate, burst, clock=time.monotonic):
        if rate <= 0:
            raise ValueError("rate 必须为正")
        self.rate = float(rate)
        self.capacity = float(max(1, burst))
        self._clock = clock
        self._tokens = self.capacity
        self._updated = self._clock()
        self._lock = threading.Lock()

    def _refill(self):
        now = self._clock()
        self._tokens = min(self.capacity, self._tokens + (now - self._updated) * self.rate)
        self._updated = now

    def take(self, timeout=None, sleep=time.sleep):
        """取一个令牌。timeout=None 表示一直等。返回是否取到。"""
        deadline = None if timeout is None else self._clock() + timeout
        while True:
            with self._lock:
                self._refill()
                if self._tokens >= 1.0:
                    self._tokens -= 1.0
                    return True
                wait = (1.0 - self._tokens) / self.rate
            if deadline is not None:
                left = deadline - self._clock()
                if left <= 0:
                    return False
                wait = min(wait, left)
            sleep(max(0.01, wait))

    @property
    def tokens(self):
        with self._lock:
            self._refill()
            return self._tokens


class Scheduler:
    """决定每个影院什么时候该抓。

    间隔 = 当前档位间隔 × 优先级倍率，再叠加随机抖动。初始时间点在各自间隔内
    均匀铺开，避免启动瞬间所有影院齐发把令牌桶一次性抽干。
    """

    def __init__(self, cinemas, clock=time.monotonic, rng=None):
        self._clock = clock
        self._rng = rng or random.Random()
        self.cinemas = list(cinemas)
        self._next = {}
        base = self._clock()
        for i, c in enumerate(self.cinemas):
            # 按序号铺开，而不是全部设成 0 —— 否则第一轮必然拥塞
            self._next[self._key(c)] = base + i * 2.0

    @staticmethod
    def _key(cinema):
        return (cinema["provider"], cinema["id"])

    def interval(self, cinema, tier):
        mult = config.PRIORITY_MULTIPLIER.get(cinema.get("priority", 1), 4.0)
        _, gap, jitter = tier
        span = gap * mult
        wobble = jitter * mult
        return max(10.0, span + self._rng.uniform(-wobble, wobble))

    def due(self, tier):
        """返回此刻到点的影院，按优先级排序（P0 先拿令牌）。"""
        now = self._clock()
        ready = [c for c in self.cinemas if self._next[self._key(c)] <= now]
        ready.sort(key=lambda c: (c.get("priority", 1), self._key(c)))
        return ready

    def mark_done(self, cinema, tier):
        self._next[self._key(cinema)] = self._clock() + self.interval(cinema, tier)

    def sleep_hint(self, tier, cap=30.0):
        """主循环该睡多久才有下一个影院到点。"""
        now = self._clock()
        if not self._next:
            return cap
        return max(0.5, min(cap, min(self._next.values()) - now))
