"""freshness 유틸 경계값 테스트."""

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.services.freshness import (
    FRESHNESS_LABEL,
    days_since,
    get_freshness,
    is_judgeable,
    needs_warning,
    today_kst,
)

TODAY = date(2026, 12, 4)


def _days_ago(n: int) -> date:
    return TODAY - timedelta(days=n)


@pytest.mark.parametrize(
    ("elapsed", "expected"),
    [
        (0, "fresh"),
        (1, "fresh"),
        (3, "fresh"),      # fresh 경계
        (4, "recent"),     # recent 시작
        (14, "recent"),    # recent 경계
        (15, "delayed"),   # delayed 시작
        (30, "delayed"),   # delayed 경계
        (31, "stale"),     # stale 시작
        (205, "stale"),    # 실제 최악 사례(김)
    ],
)
def test_get_freshness_boundaries(elapsed: int, expected: str) -> None:
    assert get_freshness(_days_ago(elapsed), TODAY) == expected


def test_no_record_is_stale() -> None:
    """조사 기록이 없으면 '오래된 가격'과 똑같이 판단을 보류한다."""
    assert get_freshness(None, TODAY) == "stale"
    assert days_since(None, TODAY) is None


def test_future_date_clamped_to_zero() -> None:
    """공표 정정으로 미래 날짜가 들어와도 음수 일수가 되지 않는다."""
    assert days_since(TODAY + timedelta(days=2), TODAY) == 0
    assert get_freshness(TODAY + timedelta(days=2), TODAY) == "fresh"


@pytest.mark.parametrize("elapsed", [0, 3, 4, 14, 15, 30])
def test_judgeable_until_30_days(elapsed: int) -> None:
    assert is_judgeable(get_freshness(_days_ago(elapsed), TODAY)) is True


@pytest.mark.parametrize("elapsed", [31, 46, 205])
def test_not_judgeable_after_30_days(elapsed: int) -> None:
    """31일 넘은 품목에는 신호등을 띄우지 않는다."""
    assert is_judgeable(get_freshness(_days_ago(elapsed), TODAY)) is False


def test_not_judgeable_without_record() -> None:
    assert is_judgeable(get_freshness(None, TODAY)) is False


@pytest.mark.parametrize(
    ("elapsed", "warn"),
    [(0, False), (14, False), (15, True), (30, True), (31, True)],
)
def test_needs_warning(elapsed: int, warn: bool) -> None:
    assert needs_warning(get_freshness(_days_ago(elapsed), TODAY)) is warn


def test_days_since_defaults_to_today_kst() -> None:
    """today를 생략하면 KST 오늘을 기준으로 센다."""
    assert days_since(today_kst()) == 0
    assert days_since(today_kst() - timedelta(days=5)) == 5


def test_today_kst_matches_seoul_clock() -> None:
    """UTC 서버에서도 한국 날짜를 반환해야 한다."""
    assert today_kst() == datetime.now(ZoneInfo("Asia/Seoul")).date()


def test_every_grade_has_label() -> None:
    assert set(FRESHNESS_LABEL) == {"fresh", "recent", "delayed", "stale"}
