"""비시즌 품목 접기 — 철 지난 품목만 숨기고, 수집 고장은 숨기지 않는지 검사."""

from datetime import date, timedelta

from app.schemas.price import PriceItem
from app.services.freshness import get_freshness
from app.services.home_picks import split_off_season
from app.services.item_season import ITEM_SEASON_MONTHS, is_off_season

TODAY = date(2026, 12, 6)


def make_item(code: str, *, days_old: int, category: str = "과일") -> PriceItem:
    recorded = TODAY - timedelta(days=days_old)
    return PriceItem(
        item_id=abs(hash(code)) % 10000,
        code=code,
        name=code,
        category=category,
        unit="1kg",
        price=1000.0,
        recorded_date=recorded,
        change_7d=None,
        change_30d=None,
        change_avg=None,
        freshness=get_freshness(recorded, TODAY),
        days_since=days_old,
    )


# ── is_off_season ─────────────────────────────────────────────────

def test_in_season_month_is_not_off_season() -> None:
    assert is_off_season("peach", 8) is False      # 복숭아 6~9월
    assert is_off_season("korean_melon", 5) is False


def test_out_of_season_month_is_off_season() -> None:
    assert is_off_season("peach", 12) is True
    assert is_off_season("korean_melon", 1) is True


def test_unknown_item_is_never_off_season() -> None:
    """엔트리가 없는 품목은 숨기지 않는다 — 수집 고장을 비시즌으로 오인하면 안 된다."""
    for month in range(1, 13):
        assert is_off_season("onion", month) is False
        assert is_off_season("totally_unknown_code", month) is False


def test_season_windows_are_valid_months() -> None:
    for code, window in ITEM_SEASON_MONTHS.items():
        assert window, f"{code}: 빈 시즌 창"
        assert all(1 <= m <= 12 for m in window), f"{code}: 월 범위 밖"


# ── split_off_season ──────────────────────────────────────────────

def test_stale_and_off_season_is_folded() -> None:
    peach = make_item("peach", days_old=74)      # stale + 12월 비시즌
    visible, off_season = split_off_season([peach], month=12)
    assert visible == []
    assert [i.code for i in off_season] == ["peach"]


def test_stale_but_in_season_stays_visible() -> None:
    """지금 조사돼야 하는데 안 된 것은 접지 않는다 — 수집 고장을 감추면 안 된다."""
    peach = make_item("peach", days_old=74)
    visible, off_season = split_off_season([peach], month=8)  # 8월은 복숭아 제철
    assert [i.code for i in visible] == ["peach"]
    assert off_season == []


def test_fresh_off_season_item_stays_visible() -> None:
    """비시즌이어도 가격이 최신이면 보여줄 이유가 있다."""
    peach = make_item("peach", days_old=1)
    visible, off_season = split_off_season([peach], month=12)
    assert [i.code for i in visible] == ["peach"]
    assert off_season == []


def test_fresh_in_season_item_stays_visible() -> None:
    onion = make_item("onion", days_old=1, category="채소")
    visible, off_season = split_off_season([onion], month=12)
    assert [i.code for i in visible] == ["onion"]
    assert off_season == []


def test_stale_unknown_item_stays_visible() -> None:
    """시즌 테이블에 없는 품목이 stale이면 회색으로라도 남는다(조사 지연 신호)."""
    squid = make_item("squid", days_old=90, category="수산")
    visible, off_season = split_off_season([squid], month=12)
    assert [i.code for i in visible] == ["squid"]
    assert off_season == []


def test_split_preserves_every_item() -> None:
    items = [
        make_item("peach", days_old=74),
        make_item("korean_melon", days_old=74),
        make_item("onion", days_old=1, category="채소"),
        make_item("squid", days_old=90, category="수산"),
    ]
    visible, off_season = split_off_season(items, month=12)
    assert len(visible) + len(off_season) == len(items)
    assert {i.code for i in visible} | {i.code for i in off_season} == {
        "peach", "korean_melon", "onion", "squid"
    }
