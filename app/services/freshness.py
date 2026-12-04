"""
가격 데이터 신선도(freshness) 판정.

오래된 조사 가격이 '오늘 가격'처럼 보이는 것을 막기 위한 공통 기준.
수집이 지연된 구간은 신호를 유지하되 경고하고, 31일을 넘긴 품목은
구매 타이밍을 아예 판단하지 않는다(신호 None).

기준 (EOLMANI_EXECUTION_PLAN.md §3):
    0~3일    fresh     최신
    4~14일   recent    최근 조사
    15~30일  delayed   ⚠ 조사 지연
    31일+    stale     ⚠ 오래된 가격  → 판단 보류
    데이터 없음          stale
"""

from datetime import date, datetime
from typing import Literal
from zoneinfo import ZoneInfo

KST = ZoneInfo("Asia/Seoul")

Freshness = Literal["fresh", "recent", "delayed", "stale"]

FRESH_MAX_DAYS = 3
RECENT_MAX_DAYS = 14
DELAYED_MAX_DAYS = 30

FRESHNESS_LABEL: dict[str, str] = {
    "fresh": "최신",
    "recent": "최근 조사",
    "delayed": "⚠ 조사 지연",
    "stale": "⚠ 오래된 가격",
}


def today_kst() -> date:
    """KST 기준 오늘 날짜.

    Railway 컨테이너는 UTC로 돌기 때문에 date.today()를 그대로 쓰면
    한국 시간 00:00~09:00 사이에 하루 전 날짜가 나온다. 날짜 비교·라벨·
    월별 추천이 전부 한 칸씩 밀리므로 달력 날짜는 항상 이 함수를 쓴다.
    """
    return datetime.now(KST).date()


def days_since(last_date: date | None, today: date | None = None) -> int | None:
    """마지막 조사일로부터 지난 일수. 조사 기록이 없으면 None.

    공표 정정 등으로 미래 날짜가 들어오면 0으로 본다(음수 일수 방지).
    """
    if last_date is None:
        return None
    return max(((today or today_kst()) - last_date).days, 0)


def get_freshness(last_date: date | None, today: date | None = None) -> Freshness:
    """마지막 조사일 → 신선도 등급. 조사 기록이 없으면 'stale'."""
    elapsed = days_since(last_date, today)
    if elapsed is None:
        return "stale"
    if elapsed <= FRESH_MAX_DAYS:
        return "fresh"
    if elapsed <= RECENT_MAX_DAYS:
        return "recent"
    if elapsed <= DELAYED_MAX_DAYS:
        return "delayed"
    return "stale"


def is_judgeable(freshness: str) -> bool:
    """구매 타이밍(신호등·추천)을 표시해도 되는 상태인지."""
    return freshness != "stale"


def needs_warning(freshness: str) -> bool:
    """가격 옆에 조사 지연 경고를 붙여야 하는 상태인지."""
    return freshness in ("delayed", "stale")
