# -*- coding: utf-8 -*-
"""猫眼 provider：商业影院的新增场次。

接口按影院查，一次只能一个影院 —— 这是请求量随影院数线性上涨的根因，
节流由 core.budget 统一负责，这里只管抓和解析。
"""
import json
import re
import ssl
import urllib.error
import urllib.request
from datetime import datetime

from .config import BJ, UA

NAME = "maoyan"
API = "https://m.maoyan.com/ajax/cinemaDetail?cinemaId=%s"
DETAIL_API = "https://m.maoyan.com/ajax/detailmovie?movieId=%s"


class Blocked(Exception):
    """疑似被风控（验证码 / 403 / 406 / 429 / 非 JSON）。"""


def now_bj():
    return datetime.now(BJ)


def fetch(cinema_id, timeout=20):
    req = urllib.request.Request(API % cinema_id, headers={
        "User-Agent": UA,
        "Referer": "https://m.maoyan.com/",
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "zh-CN,zh;q=0.9",
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout,
                                    context=ssl.create_default_context()) as r:
            raw = r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        if e.code in (403, 406, 429):
            raise Blocked("HTTP %s" % e.code) from e
        raise
    head = raw.lstrip()[:200]
    if not head.startswith("{"):
        if "verify" in raw[:2000] or "验证" in raw[:2000]:
            raise Blocked("返回验证码页面")
        raise Blocked("返回不是 JSON: %r" % head[:80])
    return json.loads(raw)


def extract(data, hall_filter="IMAX"):
    """匹配影厅的全部影片，按稳定的 movie id 聚合，绝不按片名。"""
    movies = data.get("showData", {}).get("movies")
    if not isinstance(movies, list):
        raise ValueError("接口缺少 showData.movies，保留原有状态")
    want = (hall_filter or "").upper()
    out = {}
    for movie in movies:
        shows = {}
        for group in movie.get("shows", []):
            for p in group.get("plist", []):
                day, tm = p.get("dt", ""), p.get("tm", "")
                hall, version = p.get("th", ""), p.get("tp", "")
                if want and want not in (hall + version).upper():
                    continue
                try:
                    start = datetime.fromisoformat("%sT%s" % (day, tm)).replace(tzinfo=BJ)
                except ValueError:
                    continue
                if start <= now_bj():
                    continue
                shows[(day, tm, hall, version)] = {
                    "day": day, "time": tm, "hall": hall, "version": version}
        if shows:
            if movie.get("id") is None or not movie.get("nm"):
                raise ValueError("影片缺少 id 或片名")
            mid = str(movie["id"])
            out.setdefault(mid, {"name": movie["nm"], "shows": {}})["shows"].update(shows)
    return out


def last_sellable(data, hall_filter="IMAX"):
    days = [k[0] for m in extract(data, hall_filter).values() for k in m["shows"]]
    return max(days, default="无")


def parse_release(detail):
    """只认明确的中国大陆上映/重映信息，绝不从首场时间倒推。"""
    desc = detail.get("pubDesc") or ""
    match = re.search(r"(\d{4}-\d{2}-\d{2}).*中国大陆.*(上映|重映)", desc)
    if match:
        return match.group(1), ("rerelease" if match.group(2) == "重映" else "release"), "pubDesc"
    rt = detail.get("rt") or ""
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", rt) and "中国大陆" in desc:
        return rt, "release", "rt"
    return None, None, "unknown"


def fetch_release(movie_id, timeout=10):
    req = urllib.request.Request(DETAIL_API % movie_id, headers={
        "User-Agent": UA, "Referer": "https://m.maoyan.com/"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.load(r)
    detail = data.get("detailMovie")
    if not isinstance(detail, dict) or str(detail.get("id")) != str(movie_id):
        raise ValueError("影片详情无效")
    return parse_release(detail)
