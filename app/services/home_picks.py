"""
홈 화면 집계·선정 로직.

main.py의 index() 안에 인라인으로 흩어져 있던 선정 규칙을 모은 모듈.
목적은 두 가지:
  1) "stale 품목은 추천·집계에서 제외" 규칙이 한 곳에만 있게 한다
     (전에는 히어로·특가·요약 카운트가 각각 따로 필터링해서 빠뜨리기 쉬웠다)
  2) DB 없이 테스트할 수 있게 한다
"""

from collections import Counter
from datetime import date

from app.schemas.price import PriceItem
from app.services.freshness import is_judgeable
from app.services.item_season import is_off_season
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


def pick_wait(
    items: list[PriceItem],
    signals: Signals,
    limit: int = 3,
    exclude: set[str] | None = None,
) -> list[PriceItem]:
    """🔴 '기다리는 게 좋아요' — 작년 같은 날 대비 가장 비싼 순. stale 제외.

    히어로(🟢)의 거울상이다. "오늘 뭐 사지?"의 나머지 절반은 "뭘 미룰까"인데,
    전에는 그 답이 홈에 없었다(요약 타일의 🔴 **개수**만 있었다).

    `exclude`는 같은 화면의 다른 섹션이 이미 세운 품목 — 기본은 '제철이지만
    지금은 비싸요'다. 같은 품목이 두 섹션에 겹쳐 서면 목록이 길어 보일 뿐
    정보가 늘지 않는다.

    change_avg > 0을 요구하는 이유: 신호는 1개월·1주 변동도 섞어 보므로,
    작년보다 **싼데도** red가 될 수 있다. 그런 품목에 "기다려라"라고 하면
    바로 아래 '작년 이맘때보다 저렴' 근거와 모순된다.
    """
    skip = exclude or set()
    candidates = [
        i for i in judgeable_items(items)
        if signals.get(i.code) == "red"
        and i.code not in skip
        and i.price > 0
        and i.change_avg is not None
        and i.change_avg > 0
    ]

    # 같은 그룹의 변형을 두 칸 쓰지 않는다. 세 칸 중 둘이 '호박(주키니)·
    # 호박(애호박)'이면 목록이 길어 보일 뿐 "뭘 미룰까"의 답은 하나뿐이다.
    picked: list[PriceItem] = []
    seen_groups: set[str] = set()
    for item in sorted(candidates, key=lambda i: -i.change_avg):
        if item.group_code:
            if item.group_code in seen_groups:
                continue
            seen_groups.add(item.group_code)
        picked.append(item)
        if len(picked) == limit:
            break
    return picked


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


def split_season_picks(
    picks: list[dict], items: list[PriceItem], signals: Signals
) -> tuple[list[dict], list[dict]]:
    """월별 추천을 '지금 사두면 이득'과 '제철이지만 비싼 것'으로 나눈다.

    제철이라는 이유만으로 🔴 품목을 "지금 사두면 이득" 아래 세우면 추천과
    신호가 서로 모순된다(12월 갈치가 '비쌈'인데 첫 줄에 있었다). 신호를
    지우는 대신 자리를 옮기고, 같은 카테고리의 🟢 품목을 대신 제안한다.

    비싼 picks에는 `alternative` 키가 붙는다 (후보가 없으면 None).
    반환: (recommended, expensive)
    """
    by_code = {i.code: i for i in items}
    recommended = [p for p in picks if p.get("signal") != "red"]
    expensive = [p for p in picks if p.get("signal") == "red"]

    # 이미 추천 줄에 서 있는 품목을 대체 품목으로 또 내보내지 않는다
    shown = {p.get("item_code") for p in picks}
    for pick in expensive:
        item = by_code.get(pick.get("item_code"))
        pick["alternative"] = (
            pick_alternative(item.category, items, signals, exclude=shown)
            if item is not None
            else None
        )
    return recommended, expensive


def pick_alternative(
    category: str,
    items: list[PriceItem],
    signals: Signals,
    exclude: set[str] | None = None,
) -> PriceItem | None:
    """같은 카테고리에서 지금 '살 때'인 품목 하나. 없으면 None.

    stale 품목은 judgeable_items가 걸러내므로 오래된 가격이 대체안으로
    올라오지 않는다. 평년 대비 가장 저렴한 것을 고른다.
    """
    skip = exclude or set()
    candidates = [
        i for i in judgeable_items(items)
        if i.category == category
        and i.code not in skip
        and signals.get(i.code) == "green"
        and i.change_avg is not None
    ]
    if not candidates:
        return None
    return min(candidates, key=lambda i: i.change_avg)


def split_off_season(
    items: list[PriceItem], month: int | None = None
) -> tuple[list[PriceItem], list[PriceItem]]:
    """메인 목록에 둘 품목과 "비시즌 품목 보기"로 접을 품목을 나눈다.

    접는 조건은 **stale이면서 비시즌**인 것뿐이다.
      - stale이지만 시즌 안 → 접지 않는다. 지금 조사돼야 하는데 안 된 것이라
        회색 "조사 지연"으로 보이는 게 맞다(수집 고장을 감추지 않는다).
      - 비시즌이지만 fresh → 접지 않는다. 가격이 최신이면 보여줄 이유가 있다.

    반환: (visible, off_season)
    """
    visible, off_season = [], []
    for item in items:
        if item.freshness == "stale" and is_off_season(item.code, month):
            off_season.append(item)
        else:
            visible.append(item)
    return visible, off_season


# 최빈 조사일이 이보다 오래되면 소스 공표 주기가 아니라 진짜 이상이다
_SURVEY_DELAY_WARN_DAYS = 14


def survey_basis(items: list[PriceItem], today: date) -> tuple[str | None, bool]:
    """헤더에 띄울 "언제 조사한 가격인가" 라벨. 반환: (라벨, 경고여부)

    전에는 fresh(0~3일) 비율이 80% 미만이면 무조건 "일부 품목 조사 지연"을 띄웠다.
    그런데 전국 평균은 축산만 매일 공표되고 채소·과일·곡물·수산은 주 단위라,
    그 조건이 거의 영원히 참이었다 — 경고가 상시로 켜져 정보가 아니라 소음이 됐다.

    **최빈 조사일**을 쓴다. `max()`를 쓰면 매일 들어오는 축산 9종 때문에 "12/5
    기준"이 되는데, 화면의 48종은 12/1이라 그게 오히려 거짓말이다.

    "지연"이라는 말은 진짜 지연일 때만 쓴다. 수집기가 멀쩡한데 소스가 주 단위로
    내는 건 지연이 아니라 그 데이터의 성질이다. 수집 자체가 멈춘 경우는
    /health/data와 워치독이 따로 본다.
    """
    judgeable = judgeable_items(items)
    if not judgeable:
        return None, False

    counts = Counter(i.recorded_date for i in judgeable)
    # 동점이면 더 최근 날짜를 쓴다 — 같은 비중이면 최신이 덜 오해를 부른다
    basis = max(counts, key=lambda d: (counts[d], d))
    gap = (today - basis).days

    if gap >= _SURVEY_DELAY_WARN_DAYS:
        return f"⚠ 조사 지연 — {basis.strftime('%-m/%-d')} 기준", True
    if gap <= 0:
        return None, False  # 오늘 조사분이면 굳이 알릴 것이 없다
    if gap == 1:
        return "어제 조사 기준", False
    return f"{basis.strftime('%-m/%-d')} 조사 기준", False
