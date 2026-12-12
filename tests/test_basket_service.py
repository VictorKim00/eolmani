"""장바구니 batch 조회 테스트 (Sprint 2 · 6-1).

브라우저가 localStorage의 code 목록을 그대로 보내므로, 오래된 목록에 단종
품목이 섞이거나 중복·쉼표가 들어와도 화면 전체가 실패하면 안 된다.
"""

from datetime import date, timedelta

import pytest

from app.schemas.price import PriceItem, PricesTodayResponse
from app.services import basket_service
from app.services.basket_service import MAX_BATCH_CODES, MAX_QTY, get_batch_prices, parse_qty
from app.services.freshness import get_freshness

TODAY = date(2026, 12, 4)


def make_item(
    code: str,
    price: float,
    days_old: int = 1,
    change_avg: float | None = -10.0,
    avg_year_price: float | None = None,
) -> PriceItem:
    recorded = TODAY - timedelta(days=days_old)
    return PriceItem(
        item_id=abs(hash(code)) % 10000, code=code, name=code, category="채소", unit="1kg",
        price=price, recorded_date=recorded,
        change_7d=-2.0, change_30d=-5.0, change_avg=change_avg,
        freshness=get_freshness(recorded, TODAY), days_since=days_old,
        avg_year_price=avg_year_price,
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


# ── 수량 · 절약액 (Sprint 3 · 7-3) ───────────────────────────────
#
# 기준은 작년 **같은 날** 가격(yy1_bfr_prc)이다. "평년"이 아니다.
# 합산에서 뺀 품목 수를 반드시 같이 돌려줘야 한다 — 말하지 않으면
# 적게 나온 합계가 "싸졌다"로 읽힌다.


def test_savings_sums_last_year_vs_now(prices) -> None:
    prices[""] = [
        make_item("tomato", 4000, avg_year_price=5000),
        make_item("onion", 2000, avg_year_price=2500),
    ]
    sv = get_batch_prices(None, ["tomato", "onion"]).savings
    assert (sv.baseline_total, sv.current_total) == (7500, 6000)
    assert sv.diff == 1500
    assert (sv.counted, sv.excluded) == (2, 0)


def test_savings_multiplies_by_qty(prices) -> None:
    """수량은 'KAMIS 기본 단위 × 개수'다. 단위 변환은 하지 않는다."""
    prices[""] = [make_item("tomato", 4000, avg_year_price=5000)]
    sv = get_batch_prices(None, ["tomato"], qty={"tomato": 3}).savings
    assert (sv.baseline_total, sv.current_total, sv.diff) == (15000, 12000, 3000)


def test_savings_excludes_stale_item(prices) -> None:
    """오래된 가격으로 '얼마 아꼈다'를 말할 수 없다."""
    prices[""] = [
        make_item("tomato", 4000, avg_year_price=5000),
        make_item("cabbage", 9000, days_old=200, avg_year_price=3000),
    ]
    sv = get_batch_prices(None, ["tomato", "cabbage"]).savings
    assert (sv.counted, sv.excluded) == (1, 1)
    assert sv.baseline_total == 5000   # 배추는 들어가지 않았다


def test_savings_excludes_item_without_last_year_price(prices) -> None:
    prices[""] = [
        make_item("tomato", 4000, avg_year_price=5000),
        make_item("onion", 2000, avg_year_price=None),
    ]
    sv = get_batch_prices(None, ["tomato", "onion"]).savings
    assert (sv.counted, sv.excluded) == (1, 1)


def test_savings_is_none_when_nothing_countable(prices) -> None:
    """0원은 '아낀 게 없다'로 읽힌다. 계산 대상이 없으면 말하지 않는다."""
    prices[""] = [make_item("onion", 2000, avg_year_price=None)]
    assert get_batch_prices(None, ["onion"]).savings is None


def test_savings_reports_negative_when_more_expensive(prices) -> None:
    prices[""] = [make_item("tomato", 6000, avg_year_price=5000)]
    sv = get_batch_prices(None, ["tomato"]).savings
    assert sv.diff == -1000


def test_savings_rounds_estimate_decimals(prices) -> None:
    """연쇄 추정은 소수점을 만든다 — 원 단위로 떨어뜨려 넘긴다."""
    prices[""] = [make_item("tomato", 4838.541, avg_year_price=5000.2)]
    sv = get_batch_prices(None, ["tomato"]).savings
    assert sv.current_total == 4839 and sv.baseline_total == 5000


def test_qty_defaults_to_one_and_echoes_back(prices) -> None:
    prices[""] = [make_item("tomato", 4000, avg_year_price=5000)]
    [item] = get_batch_prices(None, ["tomato"]).items
    assert item.qty == 1 and item.last_year_price == 5000


def test_parse_qty_drops_garbage_and_clamps() -> None:
    """수량은 localStorage에서 온다 — 깨진 값에 장바구니 전체가 실패하면 안 된다."""
    parsed = parse_qty("tomato:2,onion,beef:abc,:3,egg:0,rice:999")
    assert parsed == {"tomato": 2, "egg": 1, "rice": MAX_QTY}


def test_unknown_qty_code_is_ignored(prices) -> None:
    prices[""] = [make_item("tomato", 4000, avg_year_price=5000)]
    sv = get_batch_prices(None, ["tomato"], qty={"ghost": 5}).savings
    assert sv.current_total == 4000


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
