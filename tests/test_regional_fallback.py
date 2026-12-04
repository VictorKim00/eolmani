"""전국 평균이 끊긴 품목만 지역 평균으로 대체하는지 검사.

김·조기는 기간별 API에 전국 코드(sgg_cd=1000)가 없어 전국 평균이 공표되지
않는다. 지역 가격은 매일 들어오는데 기본 화면에서 몇 달 전 값이 떠 있었다.

⚠ 조건을 "지역이 더 최신이면 대체"로 두면 **거의 모든 품목이 대체된다**.
전국 평균은 공표가 2~3일 늦는 게 정상이기 때문이다(실측 50/66 품목 대체됨).
그래서 "전국 평균이 stale(31일+)일 때만" 으로 좁혔다.
"""

from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from app.schemas.price import PriceItem
from app.services.freshness import get_freshness
from app.services.price_service import apply_regional_average_fallback

TODAY = date(2026, 12, 4)


def make_item(code: str, item_id: int, days_old: int, price: float = 1000.0) -> PriceItem:
    recorded = TODAY - timedelta(days=days_old)
    return PriceItem(
        item_id=item_id, code=code, name=code, category="수산", unit="1kg",
        price=price, recorded_date=recorded,
        change_7d=-1.0, change_30d=-2.0, change_avg=-3.0,
        avg_year_price=2000.0,
        freshness=get_freshness(recorded, TODAY), days_since=days_old,
    )


class FakeDB:
    """지역 평균 집계 결과만 돌려주는 최소 스텁."""

    def __init__(self, rows):
        self._rows = rows

    def execute(self, *_args, **_kwargs):
        return SimpleNamespace(all=lambda: self._rows)


def regional_row(item_id: int, days_old: int, price: float, regions: int = 20):
    return SimpleNamespace(
        item_id=item_id, recorded_date=TODAY - timedelta(days=days_old),
        price=price, regions=regions,
    )


def test_stale_national_is_replaced_by_regional_average() -> None:
    item = make_item("laver", 1, days_old=205, price=1401.0)
    db = FakeDB([regional_row(1, days_old=1, price=1416.0, regions=16)])
    [result] = apply_regional_average_fallback(db, [item], TODAY)

    assert result.price_source == "regional_avg"
    assert result.price == pytest.approx(1416.0)
    assert result.source_region_count == 16
    assert result.freshness == "fresh"
    # 전국 평균 이력과 섞어 계산하면 가짜 변동이 생기므로 기간 변동률은 비운다
    assert result.change_7d is None and result.change_30d is None
    assert result.change_avg is not None  # 작년 같은 날 대비는 그대로 쓸 수 있다


@pytest.mark.parametrize("days_old", [0, 3, 10, 30])
def test_healthy_national_is_left_alone(days_old: int) -> None:
    """공표 지연으로 전국 평균이 며칠 늦는 건 정상 — 건드리면 안 된다."""
    item = make_item("tomato", 2, days_old=days_old, price=4099.0)
    db = FakeDB([regional_row(2, days_old=0, price=4813.0)])
    [result] = apply_regional_average_fallback(db, [item], TODAY)

    assert result.price_source == "national"
    assert result.price == pytest.approx(4099.0)
    assert result.change_7d == -1.0


def test_no_replacement_when_regional_is_also_stale() -> None:
    """둘 다 오래됐으면 대체할 이유가 없다 (제철 끝난 품목)."""
    item = make_item("peach", 3, days_old=72)
    db = FakeDB([regional_row(3, days_old=60, price=9999.0)])
    [result] = apply_regional_average_fallback(db, [item], TODAY)
    assert result.price_source == "national"


def test_no_regional_data_leaves_item_unchanged() -> None:
    item = make_item("korean_melon", 4, days_old=72)
    [result] = apply_regional_average_fallback(FakeDB([]), [item], TODAY)
    assert result.price_source == "national"


def test_empty_item_list() -> None:
    assert apply_regional_average_fallback(FakeDB([]), [], TODAY) == []
