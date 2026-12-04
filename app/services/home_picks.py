"""
홈 화면 집계·선정 로직.

main.py의 index() 안에 인라인으로 흩어져 있던 선정 규칙을 모은 모듈.
목적은 두 가지:
  1) "stale 품목은 추천·집계에서 제외" 규칙이 한 곳에만 있게 한다
     (전에는 히어로·특가·요약 카운트가 각각 따로 필터링해서 빠뜨리기 쉬웠다)
  2) DB 없이 테스트할 수 있게 한다
"""

from app.schemas.price import PriceItem
from app.services.freshness import is_judgeable
from app.services.staples import STAPLE_BONUS_PCT, STAPLE_ITEMS

Signals = dict[str, str | None]


def judgeable_items(items: list[PriceItem]) -> list[PriceItem]:
    """구매 타이밍을 판단할 수 있는(= stale 아닌) 품목만."""
    return [i for i in items if is_judgeable(i.freshness)]


def signal_counts(items: list[PriceItem], signals: Signals) -> dict:
    """
    요약 배너용 신호 분포. stale 품목은 세지 않고 excluded로 따로 알려준다.
    반환: {green, yellow, red, judgeable, excluded}
    """
    judgeable = judgeable_items(items)
    green = sum(1 for i in judgeable if signals.get(i.code) == "green")
    red = sum(1 for i in judgeable if signals.get(i.code) == "red")
    return {
        "green": green,
        "red": red,
        "yellow": len(judgeable) - green - red,
        "judgeable": len(judgeable),
        "excluded": len(items) - len(judgeable),
    }


def _hero_score(item: PriceItem) -> float:
    """낮을수록 먼저. 자주 사는 품목에 가산점을 준다."""
    bonus = STAPLE_BONUS_PCT if item.code in STAPLE_ITEMS else 0.0
    return item.change_avg - bonus


def pick_hero(items: list[PriceItem], signals: Signals, limit: int = 3) -> list[PriceItem]:
    """🟢 '지금 사기 좋아요' — 작년 같은 날 대비 저렴한 순. stale 제외.

    순수 할인율 순으로 뽑으면 붉은고추·브로콜리·파프리카처럼 변동이 큰 품목만
    올라와, "오늘 뭐 사지?"에 답이 되지 않는다. 가산점을 주되 그것만으로는
    부족할 때(자주 사는 품목이 애초에 몇 개 안 green인 날)를 대비해
    **최소 한 칸을 자주 사는 품목에 보장**한다.
    """
    candidates = [
        i for i in judgeable_items(items)
        if signals.get(i.code) == "green" and i.price > 0 and i.change_avg is not None
    ]
    ranked = sorted(candidates, key=_hero_score)
    top = ranked[:limit]

    if limit > 0 and not any(i.code in STAPLE_ITEMS for i in top):
        staple = next((i for i in ranked if i.code in STAPLE_ITEMS), None)
        if staple is not None:
            top = top[: limit - 1] + [staple]
    return top


# 이번 주 변화를 말하려면 조사 자체가 최근이어야 한다
_DEALS_FRESHNESS = ("fresh", "recent")


def pick_deals(items: list[PriceItem], limit: int = 5) -> list[PriceItem]:
    """📉 '이번 주 많이 싸진 품목' — 7일 대비 하락폭이 큰 순.

    change_7d는 '그 품목의 마지막 조사일 기준 7일 전' 대비라서, 조사가 오래
    밀린 품목에서는 오늘 이야기가 아니다. 46일 전 데이터인 오징어가 ▼10.8%로
    특가 1위였던 게 그 예다. 15일 넘게 밀린 품목(delayed·stale)은 '이번 주'라는
    섹션 이름과 맞지 않으므로 제외한다.
    """
    candidates = [
        i for i in items
        if i.freshness in _DEALS_FRESHNESS and i.change_7d is not None and i.change_7d < 0
    ]
    return sorted(candidates, key=lambda i: i.change_7d)[:limit]


def fresh_ratio(items: list[PriceItem]) -> float:
    """전체 품목 중 fresh 비율. 헤더의 '기준일' 라벨을 띄울지 판단하는 데 쓴다."""
    if not items:
        return 0.0
    return sum(1 for i in items if i.freshness == "fresh") / len(items)
