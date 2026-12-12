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
    pick_wait,
    signal_counts,
)
from app.services.signal_service import (
    SIGNAL_EMOJI,
    SIGNAL_LABEL,
    compute_signal,
    get_action,
)

TODAY = date(2026, 12, 4)


def make_item(
    code: str,
    *,
    days_old: int,
    change_avg=None,
    change_7d=None,
    price=1000.0,
    group_code: str | None = None,
) -> PriceItem:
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
        group_code=group_code,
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


# ── 조사 지연 품목이 "이번 주" 섹션에 섞이지 않는지 ──────────────

def test_deals_exclude_delayed_items() -> None:
    """'이번 주 많이 싸진 품목'인데 29일 전 조사 품목이 끼면 섹션 이름과 맞지 않는다.

    change_7d는 그 품목의 마지막 조사일 기준이라, 감귤(11/05 조사)의 -5.5%는
    10/29→11/05 변화다. 12/01 조사 품목의 -5.1%와 같은 줄에 세울 수 없다.
    """
    delayed = make_item("mandarin", days_old=29, change_7d=-5.48)
    fresh_a = make_item("cabbage_head", days_old=3, change_7d=-6.66)
    fresh_b = make_item("apple", days_old=3, change_7d=-5.09)
    deals = pick_deals([delayed, fresh_a, fresh_b])
    assert [i.code for i in deals] == ["cabbage_head", "apple"]


def test_deals_keep_recent_items() -> None:
    """4~14일 전 조사는 주간 변화로 읽어도 무리가 없어 남긴다."""
    recent = make_item("pork", days_old=7, change_7d=-9.0)
    fresh = make_item("tomato", days_old=1, change_7d=-3.0)
    assert [i.code for i in pick_deals([recent, fresh])] == ["pork", "tomato"]


# ── 자주 사는 품목 가중치 ─────────────────────────────────────────

def test_hero_prefers_staples_over_slightly_cheaper_niche_items() -> None:
    """순수 할인율 순이면 붉은고추·브로콜리 같은 품목만 올라와 장보기에 쓸모가 없다."""
    staple = make_item("tomato", days_old=1, change_avg=-30.0)
    niche = make_item("red_pepper", days_old=1, change_avg=-35.0)
    signals = {i.code: "green" for i in (staple, niche)}
    assert [i.code for i in pick_hero([staple, niche], signals, limit=2)] == ["tomato", "red_pepper"]


def test_hero_keeps_extreme_niche_discount_ahead_when_gap_is_large() -> None:
    """가산점은 가중치일 뿐, 압도적으로 싼 품목까지 밀어내지는 않는다."""
    staple = make_item("tomato", days_old=1, change_avg=-5.0)
    niche = make_item("red_pepper", days_old=1, change_avg=-40.0)
    signals = {i.code: "green" for i in (staple, niche)}
    assert [i.code for i in pick_hero([staple, niche], signals, limit=2)][0] == "red_pepper"


def test_hero_reserves_one_slot_for_a_staple() -> None:
    """가산점만으로 한 칸도 못 들어가면 마지막 칸을 자주 사는 품목에 내준다."""
    niches = [make_item(f"n{i}", days_old=1, change_avg=-40.0 + i) for i in range(3)]
    staple = make_item("egg_30", days_old=1, change_avg=-6.0)
    signals = {i.code: "green" for i in niches + [staple]}
    top = pick_hero(niches + [staple], signals, limit=3)
    assert "egg_30" in [i.code for i in top]
    assert len(top) == 3


def test_hero_without_any_staple_candidate_is_unchanged() -> None:
    niches = [make_item(f"n{i}", days_old=1, change_avg=-40.0 + i) for i in range(3)]
    signals = {i.code: "green" for i in niches}
    assert len(pick_hero(niches, signals, limit=3)) == 3


# ── 🔴 기다리는 게 좋은 품목 (Sprint 3 · 7-1) ─────────────────────

def test_wait_picks_most_expensive_first() -> None:
    cheap_red = make_item("pork", days_old=1, change_avg=6.0)
    pricey_red = make_item("apple", days_old=1, change_avg=24.0)
    signals = {i.code: "red" for i in (cheap_red, pricey_red)}
    assert [i.code for i in pick_wait([cheap_red, pricey_red], signals)] == ["apple", "pork"]


def test_wait_excludes_stale() -> None:
    """오래된 가격으로 '기다려라'라고 말하지 않는다."""
    stale = make_item("squid", days_old=60, change_avg=30.0)
    fresh = make_item("apple", days_old=1, change_avg=10.0)
    signals = {"squid": None, "apple": "red"}
    assert [i.code for i in pick_wait([stale, fresh], signals)] == ["apple"]


def test_wait_skips_red_items_that_are_cheaper_than_last_year() -> None:
    """신호는 1개월·1주 변동도 섞어 본다 — 작년보다 싼데 red인 품목이 생긴다.
    그런 품목에 '기다려라'라고 하면 바로 아래 근거 줄과 모순된다."""
    rebounding = make_item("onion", days_old=1, change_avg=-8.0)
    signals = {"onion": "red"}
    assert pick_wait([rebounding], signals) == []


def test_wait_excludes_codes_shown_in_other_section() -> None:
    """'제철이지만 비싸요'에 이미 선 품목을 또 세우지 않는다."""
    seasonal = make_item("hairtail", days_old=1, change_avg=30.0)
    other = make_item("apple", days_old=1, change_avg=10.0)
    signals = {i.code: "red" for i in (seasonal, other)}
    picked = pick_wait([seasonal, other], signals, exclude={"hairtail"})
    assert [i.code for i in picked] == ["apple"]


def test_wait_ignores_non_red_signals() -> None:
    items = [
        make_item("apple", days_old=1, change_avg=30.0),
        make_item("pear", days_old=1, change_avg=4.0),
    ]
    signals = {"apple": "red", "pear": "yellow"}
    assert [i.code for i in pick_wait(items, signals)] == ["apple"]


def test_wait_keeps_one_variant_per_group() -> None:
    """세 칸 중 둘이 '호박(주키니)·호박(애호박)'이면 답이 하나뿐인데 자리만 먹는다."""
    items = [
        make_item("zucchini", days_old=1, change_avg=40.0, group_code="pumpkin"),
        make_item("pumpkin_young", days_old=1, change_avg=33.0, group_code="pumpkin"),
        make_item("laver", days_old=1, change_avg=32.0),
        make_item("apple", days_old=1, change_avg=10.0),
    ]
    signals = {i.code: "red" for i in items}
    assert [i.code for i in pick_wait(items, signals)] == ["zucchini", "laver", "apple"]
