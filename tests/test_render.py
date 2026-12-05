# -*- coding: utf-8 -*-
from core import render

CINEMA = {"provider": "maoyan", "id": "37534", "name": "测试影城",
          "hall_filter": "IMAX", "url": "https://example.invalid/cinema"}


def hit(**kw):
    base = dict(cinema=CINEMA, name="测试电影",
                fresh={"2099-01-01": [{"time": "19:40"}]},
                detected_at="2098-12-25T12:00:00+08:00",
                release_date="2099-01-01", kind="release", first=True)
    base.update(kw)
    return render.build_hit(**base)


def test_release_label_boundaries():
    for day, want in [("2098-12-24", ""), ("2098-12-25", "上映前 7 天"),
                      ("2099-01-01", "首映日"), ("2099-01-07", "上映首周·第 7 天"),
                      ("2099-01-08", "")]:
        assert render.release_label("2099-01-01", "release", day) == want


def test_titles_cover_premiere_presale_and_rerelease():
    assert hit()["title"] == "🚨 新片首映放票"
    assert hit(kind="rerelease")["title"] == "🎞 重映关注"
    assert hit(fresh={"2099-02-10": [{"time": "14:00"}]},
               detected_at="2099-02-01T10:00:00+08:00",
               release_date="2099-02-09")["title"] == "🌟 新片预售放票"
    assert hit(release_date=None, kind=None, first=False)["title"] == "🎬 新增放票"
    assert hit(release_date=None, kind=None, first=True)["title"] == "🆕 首次监测到影片"


def test_text_contains_one_link_and_merges_times():
    h = hit(fresh={"2099-01-03": [{"time": "19:40"}, {"time": "09:45"}, {"time": "13:00"}]})
    text = render.render_text(h)
    assert text.count("https://") == 1
    assert "新增 3 场：09:45、13:00、19:40" in text          # 时间已排序
    assert "影院：测试影城" in text


def test_one_payload_renders_both_cards():
    h = hit()
    feishu, ding = render.render_feishu_card(h), render.render_dingtalk_card(h)
    assert feishu["msg_type"] == "interactive"
    assert feishu["card"]["header"]["template"] == "red"       # 首映 = 红
    buttons = [a for e in feishu["card"]["elements"] if e["tag"] == "action"
               for a in e["actions"]]
    assert [b["url"] for b in buttons] == [CINEMA["url"]]
    assert ding["msgtype"] == "actionCard"
    assert ding["actionCard"]["singleURL"] == CINEMA["url"]
    # 钉钉正文里不该出现裸链接，链接只在按钮上
    assert "https://" not in ding["actionCard"]["text"]


def test_card_without_url_omits_button():
    h = hit(cinema=dict(CINEMA, url=None))
    assert "singleURL" not in render.render_dingtalk_card(h)["actionCard"]
    assert not [e for e in render.render_feishu_card(h)["card"]["elements"]
                if e["tag"] == "action"]


def test_catalog_change_is_a_separate_shape():
    cinema = {"provider": "sstm", "id": "8", "name": "科技馆 巨幕影院", "url": None}
    h = render.build_catalog_change(
        cinema, added=[{"name": "北极：冰冻星球", "duration_min": 42}],
        removed=[{"name": "旧片", "duration_min": None}],
        detected_at="2026-12-05T20:00:00+08:00")
    assert h["kind"] == "catalog" and h["title"] == "📽 片单变更"
    text = render.render_text(h)
    assert "新增影片" in text and "下架影片" in text
    assert "42 分钟" in text
    # 能力边界必须出现在消息里，避免误以为能查场次
    assert "不提供场次时间与余票" in text
    assert render.render_dingtalk_card(h)["msgtype"] == "actionCard"
    assert render.render_feishu_card(h)["card"]["header"]["template"] == "turquoise"
