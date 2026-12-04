"""홈 가격 캐시 테스트.

캐시 키를 틀리면 "서울 사용자에게 전국 평균 가격을 보여주는" 식의 조용한
오류가 난다. DB 없이 하위 조회 함수를 스텁으로 바꿔 검증한다.
"""

from datetime import datetime, timedelta

import pytest

from app.schemas.price import PricesTodayResponse
from app.services import price_cache
from app.services.freshness import KST

NOW = datetime(2026, 12, 4, 9, 0, tzinfo=KST)


@pytest.fixture
def stub(monkeypatch):
    """get_today_prices를 호출 기록용 스텁으로 교체하고 캐시를 비운다."""
    calls: list[str] = []

    def fake(db, region_code=""):
        calls.append(region_code)
        return PricesTodayResponse(
            date=NOW.date(), region_code=region_code, count=0, items=[]
        )

    monkeypatch.setattr(price_cache, "get_today_prices", fake)
    monkeypatch.setattr(price_cache, "now_kst", lambda: NOW)
    price_cache.invalidate()
    yield calls
    price_cache.invalidate()


def test_second_call_is_served_from_cache(stub) -> None:
    price_cache.get_today_prices_cached(None, "")
    price_cache.get_today_prices_cached(None, "")
    assert stub == [""]


def test_regions_are_cached_separately(stub) -> None:
    """지역별로 키가 분리돼야 한다 — 섞이면 다른 지역 가격이 노출된다."""
    price_cache.get_today_prices_cached(None, "")
    price_cache.get_today_prices_cached(None, "1101")
    price_cache.get_today_prices_cached(None, "3112")
    assert stub == ["", "1101", "3112"]

    seoul = price_cache.get_today_prices_cached(None, "1101")
    assert seoul.region_code == "1101"
    assert stub == ["", "1101", "3112"]  # 추가 조회 없음


def test_invalidate_forces_refetch(stub) -> None:
    """수집 직후 새 가격이 TTL만큼 늦게 보이지 않도록."""
    price_cache.get_today_prices_cached(None, "")
    price_cache.invalidate()
    price_cache.get_today_prices_cached(None, "")
    assert stub == ["", ""]


def test_entry_expires_after_ttl(stub, monkeypatch) -> None:
    price_cache.get_today_prices_cached(None, "")
    monkeypatch.setattr(price_cache, "now_kst", lambda: NOW + price_cache.TTL - timedelta(seconds=1))
    price_cache.get_today_prices_cached(None, "")
    assert stub == [""]                      # 아직 유효

    monkeypatch.setattr(price_cache, "now_kst", lambda: NOW + price_cache.TTL)
    price_cache.get_today_prices_cached(None, "")
    assert stub == ["", ""]                  # 만료 후 재조회


def test_ttl_is_short_enough_to_stay_honest() -> None:
    """가격 서비스라 오래 묵히면 안 된다."""
    assert price_cache.TTL <= timedelta(minutes=5)
