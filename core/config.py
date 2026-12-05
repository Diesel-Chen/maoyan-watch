# -*- coding: utf-8 -*-
"""集中配置。凭据一律从环境变量读，绝不入库、绝不写进仓库。

时间判断全部以北京时间为准。容器里 TZ=Asia/Shanghai，但代码不依赖容器时区，
一律显式带 BJ 时区 —— 原来单脚本版踩过「本机 PDT」的坑。
"""
import json
import os
from zoneinfo import ZoneInfo

BJ = ZoneInfo("Asia/Shanghai")
_HERE = os.path.dirname(os.path.abspath(__file__))

DATABASE_URL = os.environ.get("DATABASE_URL", "")

FEISHU_WEBHOOK = os.environ.get("FEISHU_WEBHOOK", "")
DINGTALK_WEBHOOK = os.environ.get("DINGTALK_WEBHOOK", "")
DINGTALK_SECRET = os.environ.get("DINGTALK_SECRET", "")


def channels():
    """启用的通知渠道。钉钉必须 webhook + 加签同时具备。"""
    return tuple(name for name, on in (
        ("feishu", bool(FEISHU_WEBHOOK)),
        ("dingtalk", bool(DINGTALK_WEBHOOK and DINGTALK_SECRET)),
    ) if on)


# ---------------- 分时档位（北京时间，(间隔秒, 抖动秒)） ----------------
SPRINT = (20, 5)
NORMAL = (60, 20)
NIGHT = (1500, 300)
DEGRADE = (90, 30)

SPRINT_WINDOWS = [("11:00", "12:00"), ("13:30", "16:30"), ("20:30", "22:30")]
NIGHT_WINDOW = ("00:00", "08:00")

DEGRADE_SECONDS = 1800          # 熔断后维持降级时长
FAIL_ALERT_AFTER = 3            # 连续网络错误几次开始退避

# ---------------- 请求预算 ----------------
# 全局上限，所有影院共享。单影院 20s 一次 ≈ 0.05 req/s；三家同频 ≈ 0.15 req/s。
# 留足余量但封住「影院数一多就线性爆炸」的口子。
GLOBAL_MAX_RPS = float(os.environ.get("GLOBAL_MAX_RPS", "0.35"))
GLOBAL_BURST = int(os.environ.get("GLOBAL_BURST", "3"))

# 优先级 → 轮询间隔倍率。P0 按档位原速，P1 放慢 4 倍，P2（科技馆片单）半小时一次足够。
PRIORITY_MULTIPLIER = {0: 1.0, 1: 4.0, 2: 90.0}

UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
      "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 "
      "Mobile/15E148 Safari/604.1")


def load_cinemas(path=None):
    """读影院清单。CINEMAS_FILE 可覆盖，便于测试和分批放量。"""
    path = path or os.environ.get("CINEMAS_FILE") or os.path.join(_HERE, "cinemas.json")
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    out = []
    for c in data["cinemas"]:
        if not c.get("enabled", True):
            continue
        missing = {"provider", "id", "name"} - set(c)
        if missing:
            raise ValueError("影院配置缺字段 %s: %r" % (sorted(missing), c))
        out.append(c)
    if not out:
        raise ValueError("影院清单为空")
    return out
