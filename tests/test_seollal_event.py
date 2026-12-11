"""설 성수품 이벤트 — 커버율 45%라는 사실을 설계에 반영했는지 검사.

2026-12-11 조사: aT·한국물가정보 설 차례상 28품목 중 우리가 덮는 건 13~14종(45%).
밤·대추·곶감·고사리·도라지와 가공식품 8종(두부·식혜·청주·약과 등)은 KAMIS
범위 밖이라 앞으로도 안 생긴다.

**그래서 총액을 말하지 않는다.** 절반짜리 숫자는 부분적인 답이 아니라 틀린 답이다.
"""

from datetime import date, timedelta

from app.schemas.price import PriceItem
from app.services.events_service import EVENTS, get_active_event, get_event
from app.services.freshness import get_freshness
from app.services.price_service import EVENT_MOVE_THRESHOLD_PCT

SEOLLAL = date(2027, 2, 7)   # 2027 설날


def test_seollal_event_exists() -> None:
    ev = get_event("seollal")
    assert ev is not None
    assert ev["item_codes"], "품목이 비어 있으면 배너가 뜨지 않는다"


def test_seollal_does_not_show_total() -> None:
    """14종 × 1단위 합은 쌀 10kg이 대부분을 차지하는 임의의 숫자다.
    그걸 크게 띄우면 "설 장보기 비용"으로 읽힌다 — 커버율 45%인데 거짓말이 된다."""
    assert get_event("seollal")["show_total"] is False


def test_chuseok_still_shows_total() -> None:
    """기존 이벤트 동작은 바뀌면 안 된다(하위 호환)."""
    assert get_event("chuseok").get("show_total", True) is True


def test_window_covers_shopping_period() -> None:
    """성수품 구매는 설 2~3주 전부터 몰린다. 연휴 끝까지 열어둔다."""
    ev = get_event("seollal")
    assert ev["date_from"] <= SEOLLAL - timedelta(days=14)
    assert ev["date_to"] >= SEOLLAL


def test_active_only_in_window() -> None:
    assert (get_active_event(date(2027, 1, 25)) or ("",))[0] == "seollal"
    assert get_active_event(date(2026, 12, 11)) is None
    assert get_active_event(date(2027, 3, 1)) is None


def test_no_processed_food_codes() -> None:
    """두부·식혜·청주 같은 가공식품은 우리 데이터에 없다. 넣으면 조용히 빠진다."""
    codes = set(EVENTS["seollal"]["item_codes"])
    assert not (codes & {"tofu", "sikhye", "cheongju", "yakgwa"})


def test_move_threshold_is_meaningful() -> None:
    """작은 흔들림을 "오르는 중"이라 부르면 매일 바뀌어 신뢰를 잃는다."""
    assert EVENT_MOVE_THRESHOLD_PCT >= 1.0


# ── 오르는/내리는 분류 (순수 로직) ────────────────────────────────

def make(code: str, change_7d: float | None, days_old: int = 1) -> PriceItem:
    rec = date(2026, 12, 11) - timedelta(days=days_old)
    return PriceItem(
        item_id=abs(hash(code)) % 9999, code=code, name=code, category="과일",
        unit="10개", price=1000.0, recorded_date=rec, change_7d=change_7d,
        change_30d=None, change_avg=None,
        freshness=get_freshness(rec, date(2026, 12, 11)), days_since=days_old,
    )


def classify(items):
    """get_event_summary의 분류 규칙과 같은 조건 (DB 없이 검사)."""
    movers = [i for i in items if i.change_7d is not None and i.freshness != "stale"]
    rising = [i for i in movers if i.change_7d >= EVENT_MOVE_THRESHOLD_PCT]
    falling = [i for i in movers if i.change_7d <= -EVENT_MOVE_THRESHOLD_PCT]
    return rising, falling, len(movers) - len(rising) - len(falling)


def test_small_moves_are_steady() -> None:
    rising, falling, steady = classify([make("a", 1.0), make("b", -1.0), make("c", 0.0)])
    assert (len(rising), len(falling), steady) == (0, 0, 3)


def test_big_moves_are_split() -> None:
    rising, falling, steady = classify([make("a", 8.0), make("b", -8.0)])
    assert len(rising) == 1 and len(falling) == 1 and steady == 0


def test_stale_items_are_excluded() -> None:
    """조사가 밀린 품목의 7일 변화는 오늘 이야기가 아니다."""
    rising, falling, steady = classify([make("old", 20.0, days_old=200)])
    assert (len(rising), len(falling), steady) == (0, 0, 0)


def test_missing_change_is_excluded() -> None:
    rising, falling, steady = classify([make("a", None)])
    assert (len(rising), len(falling), steady) == (0, 0, 0)
