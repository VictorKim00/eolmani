"""장바구니 batch 조회 테스트 (Sprint 2 · 6-1).

브라우저가 localStorage의 code 목록을 그대로 보내므로, 오래된 목록에 단종
품목이 섞이거나 중복·쉼표가 들어와도 화면 전체가 실패하면 안 된다.
"""

from datetime import date, timedelta

import pytest

from app.schemas.price import PriceItem, PricesTodayResponse
from app.services import basket_service
from app.services.basket_service import MAX_BATCH_CODES, get_batch_prices
from app.services.freshness import get_freshness

TODAY = date(2026, 12, 4)


def make_item(code: str, price: float, days_old: int = 1, change_avg: float | None = -10.0) -> PriceItem:
    recorded = TODAY - timedelta(days=days_old)
    return PriceItem(
        item_id=abs(hash(code)) % 10000, code=code, name=code, category="채소", unit="1kg",
        price=price, recorded_date=recorded,
        change_7d=-2.0, change_30d=-5.0, change_avg=change_avg,
        freshness=get_freshness(recorded, TODAY), days_since=days_old,
    )


@pytest.fixture
def prices(monkeypatch):
    """지역별 가격표를 주입한다. {region_code: [PriceItem, ...]}"""
    tables: dict[str, list[PriceItem]] = {}

    def fake(db, region_code=""):
        return PricesTodayResponse(
            date=TODAY, region_code=region_code,
            count=len(tables.get(region_code, [])), items=tables.get(region_code, []),
        )

    monkeypatch.setattr(basket_service, "get_today_prices_cached", fake)
    return tables


def test_returns_requested_items_only(prices) -> None:
    prices[""] = [make_item("tomato", 4099), make_item("egg_30", 6955), make_item("onion", 2351)]
    result = get_batch_prices(None, ["tomato", "onion"])
    assert [i.code for i in result.items] == ["tomato", "onion"]
    assert result.count == 2


def test_unknown_codes_are_reported_not_fatal(prices) -> None:
    """단종 품목이 섞여도 나머지는 정상으로 돌려준다."""
    prices[""] = [make_item("tomato", 4099)]
    result = get_batch_prices(None, ["tomato", "ghost_item"])
    assert [i.code for i in result.items] == ["tomato"]
    assert result.unknown_codes == ["ghost_item"]


def test_empty_request(prices) -> None:
    prices[""] = [make_item("tomato", 4099)]
    result = get_batch_prices(None, [])
    assert result.count == 0 and result.items == [] and result.unknown_codes == []


def test_blank_and_duplicate_codes_are_cleaned(prices) -> None:
    prices[""] = [make_item("tomato", 4099)]
    result = get_batch_prices(None, ["tomato", "", "  ", "tomato"])
    assert result.count == 1


def test_limit_is_enforced(prices) -> None:
    """상한이 없으면 쿼리스트링 하나로 전 품목을 반복 조회하게 만들 수 있다."""
    prices[""] = [make_item(f"i{n}", 1000 + n) for n in range(MAX_BATCH_CODES + 10)]
    result = get_batch_prices(None, [f"i{n}" for n in range(MAX_BATCH_CODES + 10)])
    assert result.count == MAX_BATCH_CODES


def test_stale_item_has_no_signal(prices) -> None:
    prices[""] = [make_item("cabbage", 4953, days_old=200)]
    [item] = get_batch_prices(None, ["cabbage"]).items
    assert item.signal is None and item.freshness == "stale"


def test_region_adds_national_comparison(prices) -> None:
    """'우리 동네가 싼가'가 장바구니의 핵심 질문이다."""
    prices["1101"] = [make_item("tomato", 3750)]
    prices[""] = [make_item("tomato", 4099)]
    [item] = get_batch_prices(None, ["tomato"], region_code="1101").items
    assert item.price == 3750
    assert item.national_price == 4099
    assert item.region_vs_national_pct == pytest.approx(-8.5, abs=0.1)


def test_region_without_national_data_omits_comparison(prices) -> None:
    prices["1101"] = [make_item("local_only", 1000)]
    prices[""] = []
    [item] = get_batch_prices(None, ["local_only"], region_code="1101").items
    assert item.national_price is None and item.region_vs_national_pct is None


def test_nationwide_request_has_no_self_comparison(prices) -> None:
    """전국 평균을 보는 중이면 '전국 대비'는 의미가 없다."""
    prices[""] = [make_item("tomato", 4099)]
    [item] = get_batch_prices(None, ["tomato"]).items
    assert item.national_price is None and item.region_vs_national_pct is None


# ── 그룹 내 쿠팡 링크 공유 ────────────────────────────────────────

from app.services.price_service import _share_group_coupang_urls  # noqa: E402


def group_item(code: str, group: str | None, url: str | None) -> PriceItem:
    return PriceItem(
        item_id=abs(hash(code)) % 10000, code=code, name=code, category="채소", unit="1포기",
        price=1000.0, recorded_date=TODAY, change_7d=None, change_30d=None, change_avg=None,
        group_code=group, coupang_url=url,
    )


def test_group_sibling_url_is_shared() -> None:
    """계절 품종을 추가할 때마다 파트너스 링크를 새로 만들지 않으면 추적이 끊긴다."""
    items = [
        group_item("cabbage_fall", "cabbage", None),
        group_item("cabbage", "cabbage", "https://link.coupang.com/a/abc"),
    ]
    _share_group_coupang_urls(items)
    assert items[0].coupang_url == "https://link.coupang.com/a/abc"


def test_existing_url_is_not_overwritten() -> None:
    items = [
        group_item("cabbage_fall", "cabbage", "https://link.coupang.com/a/own"),
        group_item("cabbage", "cabbage", "https://link.coupang.com/a/abc"),
    ]
    _share_group_coupang_urls(items)
    assert items[0].coupang_url == "https://link.coupang.com/a/own"


def test_ungrouped_item_is_untouched() -> None:
    items = [group_item("tomato", None, None), group_item("cabbage", "cabbage", "https://link.coupang.com/a/abc")]
    _share_group_coupang_urls(items)
    assert items[0].coupang_url is None


def test_group_without_any_url_stays_empty() -> None:
    items = [group_item("a", "g", None), group_item("b", "g", None)]
    _share_group_coupang_urls(items)
    assert all(i.coupang_url is None for i in items)
