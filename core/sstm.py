# -*- coding: utf-8 -*-
"""上海科技馆 provider：片单变更。

科技馆不在猫眼。官网是 Vue SPA，但后端（RuoYi）暴露了两个无需认证的 GET，
接口与能力边界见 docs/targets.md。关键限制：**没有任何场次时间与余票数据**，
所以这里只能做「片单变更」，和猫眼的「新增放票」是不同语义。
"""
import json
import ssl
import urllib.request

from .config import UA

NAME = "sstm"
BASE = "https://www.sstm.org.cn/prod-api"
CINEMA_LIST = BASE + "/rese/system/cinema/list"
MOVIE_LIST = BASE + "/rese/system/movic/list"


def _get(url, timeout=20):
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Referer": "https://www.sstm.org.cn/",
        "Accept": "application/json",
    })
    with urllib.request.urlopen(req, timeout=timeout,
                                context=ssl.create_default_context()) as r:
        body = json.loads(r.read().decode("utf-8", "replace"))
    if body.get("code") != 200:
        raise RuntimeError("科技馆接口返回 %r" % body.get("code"))
    return body.get("data") or []


def halls():
    """全部影厅。cinType: 1=巨幕 2=球幕 3=四维 4=明日剧场 5=风洞剧场。"""
    return [{"id": str(c["id"]), "cin_type": str(c.get("cinType") or ""),
             "name": c.get("cinName") or "", "site": c.get("site") or ""}
            for c in _get(CINEMA_LIST)]


def catalog(hall_id):
    """某个影厅当前的片单。影片用 cinID 关联影厅。"""
    want = str(hall_id)
    out = []
    for m in _get(MOVIE_LIST):
        if str(m.get("cinID") or "") != want:
            continue
        duration = m.get("timeLen")
        try:
            duration = int(duration) if duration not in (None, "") else None
        except (TypeError, ValueError):
            duration = None
        out.append({
            "id": str(m["id"]),
            "name": (m.get("movName") or "").strip(),
            "duration_min": duration,
            "info": (m.get("info") or "").strip() or None,
            "cover": m.get("cover") or None,
        })
    return out
