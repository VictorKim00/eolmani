"""오래된 가격(stale)이 신호·추천·집계에 새지 않는지 검사."""

from datetime import date, timedelta

import pytest

from app.schemas.price import PriceItem
from app.services.freshness import get_freshness
from app.services.home_picks import (
    fresh_ratio,
    judgeable_items,
    pick_deals,
    pick_hero,
    signal_counts,
)
from app.services.signal_service import (
    SIGNAL_EMOJI,
    SIGNAL_LABEL,
    compute_signal,
    get_action,
)

TODAY = date(2026, 12, 4)


def make_item(code: str, *, days_old: int, change_avg=None, change_7d=None, price=1000.0) -> PriceItem:
    recorded = TODAY - timedelta(days=days_old)
    return PriceItem(
        item_id=hash(code) % 10000,
        code=code,
        name=code,
        category="채소",
        unit="1kg",
        price=price,
        recorded_date=recorded,
        change_7d=change_7d,
        change_30d=None,
        change_avg=change_avg,
        freshness=get_freshness(recorded, TODAY),
        days_since=days_old,
    )


# ── compute_signal ────────────────────────────────────────────────

@pytest.mark.parametrize("freshness", ["fresh", "recent", "delayed"])
def test_signal_given_while_judgeable(freshness: str) -> None:
    assert compute_signal(-20.0, -10.0, -5.0, freshness) == "green"
    assert compute_signal(20.0, 10.0, 5.0, freshness) == "red"
    assert compute_signal(0.0, 0.0, 0.0, freshness) == "yellow"


def test_stale_returns_no_signal() -> None:
    """31일 넘은 품목은 아무리 싸 보여도 신호를 내지 않는다."""
    assert compute_signal(-38.0, -20.0, -10.0, "stale") is None
    assert compute_signal(38.0, 20.0, 10.0, "stale") is None


def test_default_freshness_keeps_old_behaviour() -> None:
    """freshness 인자를 생략한 기존 호출은 그대로 동작해야 한다."""
    assert compute_signal(-20.0, None, None) == "green"


def test_signal_label_and_emoji_cover_none() -> None:
    """템플릿이 signal_label[None] 로 바로 조회하므로 키가 있어야 한다."""
    assert SIGNAL_LABEL[None]
    assert SIGNAL_EMOJI[None]


# ── get_action ────────────────────────────────────────────────────

def test_action_is_withheld_when_stale() -> None:
    action = get_action(None, -10.0, -10.0, {"pct_diff": -20}, "stale")
    assert action["type"] == "unknown"
    assert "판단하지 않습니다" in action["title"]


def test_action_normal_when_fresh() -> None:
    action = get_action("green", -8.0, -10.0, None, "fresh")
    assert action["type"] == "buy_now"


# ── 집계·추천에서 제외 ────────────────────────────────────────────

def test_judgeable_items_drops_stale() -> None:
    items = [make_item("fresh_one", days_old=1), make_item("old_one", days_old=46)]
    assert [i.code for i in judgeable_items(items)] == ["fresh_one"]


def test_hero_excludes_stale_even_if_cheapest() -> None:
    """stale 품목이 평년 대비 가장 저렴해도 히어로에 올라오지 않는다."""
    stale_cheap = make_item("korean_melon", days_old=72, change_avg=-23.2)
    fresh_ok = make_item("tomato", days_old=3, change_avg=-5.9)
    signals = {i.code: compute_signal(i.change_avg, None, None, i.freshness) for i in (stale_cheap, fresh_ok)}
    assert signals["korean_melon"] is None
    assert [i.code for i in pick_hero([stale_cheap, fresh_ok], signals)] == ["tomato"]


def test_deals_exclude_stale_squid_case() -> None:
    """46일 전 데이터인 오징어가 특가 1위를 차지하던 실제 사례."""
    squid = make_item("squid", days_old=46, change_7d=-10.81)
    cabbage = make_item("cabbage_head", days_old=3, change_7d=-6.66)
    deals = pick_deals([squid, cabbage])
    assert [i.code for i in deals] == ["cabbage_head"]


def test_signal_counts_reports_excluded() -> None:
    items = [
        make_item("a", days_old=1, change_avg=-20.0),
        make_item("b", days_old=1, change_avg=20.0),
        make_item("c", days_old=1, change_avg=0.0),
        make_item("d", days_old=60, change_avg=-20.0),
        make_item("e", days_old=200, change_avg=-20.0),
    ]
    signals = {i.code: compute_signal(i.change_avg, None, None, i.freshness) for i in items}
    counts = signal_counts(items, signals)
    assert counts == {"green": 1, "yellow": 1, "red": 1, "judgeable": 3, "excluded": 2}
    assert counts["green"] + counts["yellow"] + counts["red"] == counts["judgeable"]


def test_fresh_ratio() -> None:
    items = [make_item("a", days_old=1), make_item("b", days_old=1), make_item("c", days_old=40)]
    assert fresh_ratio(items) == pytest.approx(2 / 3)
    assert fresh_ratio([]) == 0.0
