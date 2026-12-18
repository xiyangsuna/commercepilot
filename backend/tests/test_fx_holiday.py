"""FX（Frankfurter）+ 节假日（holiday-cn）借用接入测试：解析层契约。"""
import pytest

from app.connectors.fx import parse_fallback, parse_frankfurter, FxUpstreamError
from app.connectors.holiday_cn import parse_holidays, HolidayUpstreamError


def test_parse_frankfurter():
    out = parse_frankfurter({"base": "USD", "date": "2026-12-16",
                             "rates": {"CNY": 6.7118, "EUR": 0.93423}})
    assert out["rates"]["CNY"] == 6.7118 and out["date"] == "2026-12-16"


def test_parse_frankfurter_empty_raises():
    with pytest.raises(FxUpstreamError):
        parse_frankfurter({"rates": {}})


def test_parse_fallback():
    out = parse_fallback({"result": "success", "base_code": "USD",
                          "time_last_update_utc": "Wed, 17 Dec 2026 00:00:01 +0000",
                          "rates": {"CNY": 6.71}})
    assert out["rates"]["CNY"] == 6.71


def test_parse_holidays():
    out = parse_holidays({"days": [
        {"date": "2026-01-01", "name": "元旦", "isOffDay": True},
        {"date": "2026-01-04", "name": "元旦", "isOffDay": False},
        {"bad": 1}]})
    assert len(out) == 2 and out[0]["is_off_day"] is True


def test_parse_holidays_empty_raises():
    with pytest.raises(HolidayUpstreamError):
        parse_holidays({"days": []})


def test_registry_has_new_sources():
    from app.sources.registry import SOURCES
    ids = {s["id"] for s in SOURCES}
    assert {"frankfurter-fx", "holiday-cn"} <= ids
