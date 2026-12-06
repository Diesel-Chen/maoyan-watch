# -*- coding: utf-8 -*-
"""渠道中立的内容构建 + 各渠道渲染。

build_hit / build_catalog_change 产出结构化内容，是所有渠道的唯一事实来源；
render_text 与两个 render_*_card 都从它渲染。入库存结构化 payload，
发送时按渠道渲染 —— 一行记录可渲染任一渠道。
"""
from datetime import datetime

from .config import BJ

WEEKDAYS = "一二三四五六日"
_HEADER_COLORS = {"🚨": "red", "🌟": "orange", "🆕": "blue", "🎞": "purple",
                  "🎬": "grey", "📽": "turquoise"}
_BUTTON = "🎟 前往影院购票"


def release_label(release_date, kind, day):
    """某个观影日相对上映日的位置。day/release_date 均为 YYYY-MM-DD。"""
    if not release_date:
        return "上映日期未知"
    delta = (datetime.strptime(day, "%Y-%m-%d").date() -
             datetime.strptime(release_date, "%Y-%m-%d").date()).days
    prefix = "重映" if kind == "rerelease" else "上映"
    if -7 <= delta < 0:
        return "%s前 %d 天" % (prefix, -delta)
    if delta == 0:
        return "重映首日" if kind == "rerelease" else "首映日"
    if 0 < delta <= 6:
        return "%s首周·第 %d 天" % (prefix, delta + 1)
    return ""


def build_hit(cinema, name, fresh, detected_at, release_date=None, kind=None, first=False):
    """商业影院新增场次。fresh 是 {day: [show, ...]}。"""
    found = detected_at if isinstance(detected_at, datetime) else datetime.fromisoformat(detected_at)
    found = found.astimezone(BJ)
    days = sorted(fresh)
    labels = {release_label(release_date, kind, d) for d in days}
    label_now = release_label(release_date, kind, found.date().isoformat())
    if kind == "rerelease":
        title = "🎞 重映关注"
    elif "首映日" in labels or label_now == "首映日":
        title = "🚨 新片首映放票"
    elif release_date and release_date > found.date().isoformat():
        title = "🌟 新片预售放票"
    elif any("首周" in x for x in labels | {label_now}):
        title = "🆕 新片首周放票"
    elif first:
        title = "🆕 首次监测到影片"
    else:
        title = "🎬 新增放票"

    rows = []
    for day in days:
        date = datetime.strptime(day, "%Y-%m-%d")
        rows.append({
            "date": "%d 月 %d 日（周%s）" % (date.month, date.day, WEEKDAYS[date.weekday()]),
            "flag": release_label(release_date, kind, day) if release_date else "",
            "count": len(fresh[day]),
            "times": "、".join(s["time"] for s in sorted(fresh[day], key=lambda s: s["time"])),
        })
    return {
        "kind": "showtime",
        "title": title,
        "movie": name,
        "cinema": cinema["name"],
        "hall": cinema.get("hall_filter") or "",
        "first": bool(first),
        "release": ("%s日期：%s" % ("重映" if kind == "rerelease" else "上映", release_date)
                    + ("｜%s" % label_now if label_now else "")) if release_date
                   else "上映日期暂未查到",
        "days": rows,
        "found": "%d 月 %d 日 %02d:%02d" % (found.month, found.day, found.hour, found.minute),
        "url": cinema.get("url") or "",
    }


def build_catalog_change(cinema, added, removed, detected_at):
    """科技馆片单变更。和放票是不同语义，所以标题和正文都另起一套。"""
    found = detected_at if isinstance(detected_at, datetime) else datetime.fromisoformat(detected_at)
    found = found.astimezone(BJ)
    return {
        "kind": "catalog",
        "title": "📽 片单变更",
        "cinema": cinema["name"],
        "added": [{"name": f["name"], "duration_min": f.get("duration_min")} for f in added],
        "removed": [{"name": f["name"], "duration_min": f.get("duration_min")} for f in removed],
        "found": "%d 月 %d 日 %02d:%02d" % (found.month, found.day, found.hour, found.minute),
        "url": cinema.get("url") or "",
        "note": "科技馆接口不提供场次时间与余票，仅能监测片单变化",
    }


def _hall_suffix(hit):
    return "%s 厅" % hit["hall"] if hit.get("hall") else ""


def _day_line(row):
    flag = "【%s】" % row["flag"] if row["flag"] else ""
    return "%s%s｜新增 %d 场：%s" % (row["date"], flag, row["count"], row["times"])


def _film_line(f):
    return "《%s》%s" % (f["name"], " %s 分钟" % f["duration_min"] if f.get("duration_min") else "")


def render_text(hit):
    """纯文本版，用于入库留痕与卡片不可用时回退。"""
    if hit["kind"] == "catalog":
        parts = ["%s｜%s" % (hit["title"], hit["cinema"])]
        if hit["added"]:
            parts.append("新增影片：\n" + "\n".join("· " + _film_line(f) for f in hit["added"]))
        if hit["removed"]:
            parts.append("下架影片：\n" + "\n".join("· " + _film_line(f) for f in hit["removed"]))
        parts.append(hit["note"])
        parts.append("发现时间（北京时间）：%s" % hit["found"])
        if hit["url"]:
            parts.append("🎟 影院信息：%s" % hit["url"])
        return "\n\n".join(parts)

    suffix = _hall_suffix(hit)
    head = "%s｜《%s》%s" % (hit["title"], hit["movie"], suffix) if suffix \
        else "%s｜《%s》" % (hit["title"], hit["movie"])
    parts = [head, "影院：%s" % hit["cinema"]]
    if hit["first"]:
        parts.append("本监控首次发现该影片的 %s 排片（不代表影片首次上映）" % (hit["hall"] or "该厅"))
    parts.append(hit["release"])
    parts.extend(_day_line(r) for r in hit["days"])
    parts.append("发现时间（北京时间）：%s" % hit["found"])
    if hit["url"]:
        parts.append("🎟 前往影院购票：%s" % hit["url"])
    return "\n\n".join(parts)


def render_feishu_card(hit):
    color = _HEADER_COLORS.get(hit["title"][0], "blue")
    if hit["kind"] == "catalog":
        body = ["**%s**" % hit["cinema"]]
        if hit["added"]:
            body.append("**新增**\n" + "\n".join("· " + _film_line(f) for f in hit["added"]))
        if hit["removed"]:
            body.append("**下架**\n" + "\n".join("· " + _film_line(f) for f in hit["removed"]))
        elements = [{"tag": "div", "text": {"tag": "lark_md", "content": "\n".join(body)}},
                    {"tag": "hr"},
                    {"tag": "note", "elements": [{"tag": "plain_text", "content": hit["note"]}]}]
    else:
        suffix = "｜%s" % _hall_suffix(hit) if hit.get("hall") else ""
        body = ["**《%s》**%s" % (hit["movie"], suffix), "影院：%s" % hit["cinema"], hit["release"]]
        if hit["first"]:
            body.append("本监控首次发现该影片的 %s 排片（不代表影片首次上映）" % (hit["hall"] or "该厅"))
        shows = ["**%s**%s\n新增 %d 场：%s"
                 % (r["date"], "【%s】" % r["flag"] if r["flag"] else "", r["count"], r["times"])
                 for r in hit["days"]]
        elements = [{"tag": "div", "text": {"tag": "lark_md", "content": "\n".join(body)}},
                    {"tag": "hr"},
                    {"tag": "div", "text": {"tag": "lark_md", "content": "\n".join(shows)}}]
    elements.append({"tag": "note", "elements": [
        {"tag": "plain_text", "content": "发现时间（北京时间）：%s" % hit["found"]}]})
    if hit["url"]:
        elements.append({"tag": "action", "actions": [
            {"tag": "button", "type": "primary", "url": hit["url"],
             "text": {"tag": "plain_text", "content": _BUTTON}}]})
    return {"msg_type": "interactive", "card": {
        "config": {"wide_screen_mode": True},
        "header": {"template": color,
                   "title": {"tag": "plain_text", "content": "%s｜%s" % (hit["title"], hit["cinema"])}},
        "elements": elements}}


def render_dingtalk_card(hit):
    """钉钉 markdown 是子集：无表格，单换行不断行，所以段落一律空行分隔。"""
    if hit["kind"] == "catalog":
        lines = ["#### %s" % hit["title"], "**%s**" % hit["cinema"]]
        if hit["added"]:
            lines.append("**新增**")
            lines.extend("- " + _film_line(f) for f in hit["added"])
        if hit["removed"]:
            lines.append("**下架**")
            lines.extend("- " + _film_line(f) for f in hit["removed"])
        lines.append("> %s" % hit["note"])
        summary = "%s｜%s" % (hit["title"], hit["cinema"])
    else:
        suffix = "｜%s" % _hall_suffix(hit) if hit.get("hall") else ""
        lines = ["#### %s" % hit["title"], "**《%s》**%s" % (hit["movie"], suffix),
                 "影院：%s" % hit["cinema"], hit["release"]]
        if hit["first"]:
            lines.append("本监控首次发现该影片的 %s 排片（不代表影片首次上映）" % (hit["hall"] or "该厅"))
        lines.extend("**%s**%s｜新增 %d 场：%s"
                     % (r["date"], "【%s】" % r["flag"] if r["flag"] else "", r["count"], r["times"])
                     for r in hit["days"])
        summary = "%s｜《%s》" % (hit["title"], hit["movie"])
    lines.append("> 发现时间（北京时间）：%s" % hit["found"])
    card = {"title": summary, "text": "\n\n".join(lines)}
    if hit["url"]:
        card["singleTitle"] = _BUTTON
        card["singleURL"] = hit["url"]
    return {"msgtype": "actionCard", "actionCard": card}


def render_email(hit):
    """邮件：返回 (主题, 纯文本正文)。主题要能在收件箱列表里一眼看懂。"""
    if hit["kind"] == "catalog":
        subject = "【%s】%s" % (hit["cinema"], hit["title"].split(" ", 1)[-1])
    else:
        subject = "%s｜《%s》@%s" % (hit["title"].split(" ", 1)[-1],
                                    hit["movie"], hit["cinema"])
    return subject, render_text(hit)
