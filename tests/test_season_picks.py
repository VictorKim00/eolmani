"""월별 추천에 '비쌈' 신호 품목이 서지 않는지, 대체 품목이 올바른지 검사.

제철이라는 이유로 🔴 품목을 "지금 사두면 이득" 아래 세우면 추천과 신호가
모순된다. 분리 규칙과 대체 품목 선정 규칙을 고정한다.
"""

from datetime import date, timedelta

from app.schemas.price import PriceItem
from app.services.freshness import get_freshness
from app.services.home_picks import pick_alternative, split_season_picks

TODAY = date(2026, 12, 4)


def make_item(
    code: str,
    *,
    category: str = "수산",
    days_old: int = 0,
    change_avg: float | None = -10.0,
    price: float = 1000.0,
) -> PriceItem:
    recorded = TODAY - timedelta(days=days_old)
    return PriceItem(
        item_id=abs(hash(code)) % 10000,
        code=code,
        name=code,
        category=category,
        unit="1kg",
        price=price,
        recorded_date=recorded,
        change_7d=None,
        change_30d=None,
        change_avg=change_avg,
        freshness=get_freshness(recorded, TODAY),
        days_since=days_old,
    )


def pick(code: str, signal: str | None) -> dict:
    return {"name": code, "item_code": code, "emoji": "🐟", "reason": "제철", "signal": signal}


# ── split_season_picks ────────────────────────────────────────────

def test_red_pick_moves_out_of_recommendations() -> None:
    """갈치(비쌈)는 추천에서 빠지고 expensive로 간다."""
    picks = [pick("hairtail", "red"), pick("mackerel", "yellow"), pick("mandarin", "green")]
    items = [make_item("hairtail"), make_item("mackerel"), make_item("mandarin")]
    signals = {"hairtail": "red", "mackerel": "yellow", "mandarin": "green"}

    recommended, expensive = split_season_picks(picks, items, signals)

    assert [p["item_code"] for p in recommended] == ["mackerel", "mandarin"]
    assert [p["item_code"] for p in expensive] == ["hairtail"]


def test_pick_without_signal_stays_recommended() -> None:
    """신호를 못 낸 품목(지역 데이터 없음)은 비쌈이 아니므로 그대로 둔다."""
    picks = [pick("hairtail", None)]
    recommended, expensive = split_season_picks(picks, [make_item("hairtail")], {})
    assert len(recommended) == 1
    assert expensive == []


def test_expensive_pick_gets_same_category_green_alternative() -> None:
    picks = [pick("hairtail", "red")]
    items = [
        make_item("hairtail", category="수산"),
        make_item("mackerel", category="수산", change_avg=-20.0, price=4500.0),
        make_item("onion", category="채소", change_avg=-40.0),
    ]
    signals = {"hairtail": "red", "mackerel": "green", "onion": "green"}

    _, expensive = split_season_picks(picks, items, signals)

    # 같은 카테고리(수산)에서만 고른다 — 더 싼 양파(채소)를 집지 않는다
    assert expensive[0]["alternative"].code == "mackerel"


def test_no_alternative_when_category_has_no_green() -> None:
    picks = [pick("hairtail", "red")]
    items = [make_item("hairtail"), make_item("squid")]
    signals = {"hairtail": "red", "squid": "yellow"}

    _, expensive = split_season_picks(picks, items, signals)

    assert expensive[0]["alternative"] is None


def test_alternative_is_not_already_shown_pick() -> None:
    """이미 추천 줄에 선 품목을 대체안으로 또 내보내지 않는다."""
    picks = [pick("hairtail", "red"), pick("mackerel", "green")]
    items = [make_item("hairtail"), make_item("mackerel"), make_item("squid", change_avg=-5.0)]
    signals = {"hairtail": "red", "mackerel": "green", "squid": "green"}

    _, expensive = split_season_picks(picks, items, signals)

    assert expensive[0]["alternative"].code == "squid"


# ── pick_alternative ──────────────────────────────────────────────

def test_alternative_excludes_stale_items() -> None:
    """오래된 가격이 대체안으로 올라오면 안 된다 (31일+ = stale)."""
    stale_cheap = make_item("peach", days_old=40, change_avg=-50.0)
    fresh_ok = make_item("mackerel", days_old=1, change_avg=-5.0)
    signals = {"peach": "green", "mackerel": "green"}

    assert pick_alternative("수산", [stale_cheap, fresh_ok], signals).code == "mackerel"


def test_alternative_picks_cheapest_vs_annual() -> None:
    items = [
        make_item("a", change_avg=-5.0),
        make_item("b", change_avg=-30.0),
        make_item("c", change_avg=-12.0),
    ]
    signals = {"a": "green", "b": "green", "c": "green"}

    assert pick_alternative("수산", items, signals).code == "b"


def test_alternative_skips_items_without_change_avg() -> None:
    items = [make_item("a", change_avg=None)]
    assert pick_alternative("수산", items, {"a": "green"}) is None
