# -*- coding: utf-8 -*-
import json

import pytest

from core import maoyan


def snapshot(*movies):
    return {"showData": {"movies": list(movies)}}


def movie(mid="1", name="测试电影", days=("2099-01-02",),
          hall="IMAX 激光厅", times=("19:40",), version="2D"):
    return {"id": mid, "nm": name, "shows": [{"plist": [
        {"dt": d, "tm": t, "th": hall, "tp": version, "seqNo": "a"}
        for d in days for t in times]}]}


def test_extract_keeps_imax_and_drops_ordinary_hall():
    got = maoyan.extract(snapshot(movie(hall="普通厅"), movie("2", hall="IMAX 激光厅")))
    assert list(got) == ["2"]


def test_extract_matches_imax_in_version_not_just_hall():
    got = maoyan.extract(snapshot(movie(hall="1号厅", version="IMAX 2D")))
    assert len(got) == 1


def test_extract_handles_three_real_hall_namings():
    """三家目标影院的厅名写法各不相同，子串匹配必须都命中。"""
    for hall in ("IMAX 激光厅", "激光IMAX厅-儿童需购票", "1号IMAX厅(激光)-儿童需购票"):
        assert len(maoyan.extract(snapshot(movie(hall=hall)))) == 1, hall


def test_extract_empty_hall_filter_keeps_everything():
    got = maoyan.extract(snapshot(movie(hall="普通厅")), hall_filter="")
    assert len(got) == 1


def test_extract_dedupes_and_ignores_rotating_seqno():
    m = movie()
    m["shows"][0]["plist"] *= 2
    m["shows"][0]["plist"][0]["seqNo"] = "rotated"
    got = maoyan.extract(snapshot(m))
    assert len(got["1"]["shows"]) == 1


def test_extract_drops_past_showtimes():
    assert maoyan.extract(snapshot(movie(days=("2000-01-01",)))) == {}


def test_extract_rejects_payload_without_movies():
    with pytest.raises(ValueError):
        maoyan.extract({"error": "bad"})


def test_extract_rejects_movie_missing_id_or_name():
    bad = movie()
    bad["nm"] = ""
    with pytest.raises(ValueError):
        maoyan.extract(snapshot(bad))


def test_same_name_different_id_stay_separate():
    got = maoyan.extract(snapshot(movie("1"), movie("2")))
    assert set(got) == {"1", "2"}


def test_parse_release_prefers_mainland_and_detects_rerelease():
    assert maoyan.parse_release(
        {"rt": "2019-04-24", "pubDesc": "2026-09-25中国大陆重映"})[:2] == ("2026-09-25", "rerelease")
    assert maoyan.parse_release(
        {"rt": "2099-01-01", "pubDesc": "2099-01-01中国大陆上映"})[:2] == ("2099-01-01", "release")
    # 非中国大陆的日期不采用
    assert maoyan.parse_release({"rt": "2099-01-01", "pubDesc": "2099-01-01美国上映"})[0] is None
    assert maoyan.parse_release({})[0] is None


def test_blocked_detection(monkeypatch):
    import urllib.error

    def raise_http(*a, **kw):
        raise urllib.error.HTTPError("u", 403, "forbidden", {}, None)

    monkeypatch.setattr(maoyan.urllib.request, "urlopen", raise_http)
    with pytest.raises(maoyan.Blocked):
        maoyan.fetch("37534")


def test_non_json_response_is_blocked(monkeypatch):
    class Resp:
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False
        def read(self):
            return "<html>请完成验证</html>".encode()

    monkeypatch.setattr(maoyan.urllib.request, "urlopen", lambda *a, **kw: Resp())
    with pytest.raises(maoyan.Blocked):
        maoyan.fetch("37534")
