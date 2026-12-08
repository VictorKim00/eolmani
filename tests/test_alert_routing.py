"""알림 라우팅 — 종류별 쿨다운과 전국 평균 정지 감지.

전역 쿨다운 하나로 두면 품종 경고가 울린 뒤 6시간 동안 수집 장애 알림이 막힌다.
정작 중요한 알림이 조용히 삼켜지는 구조라 종류별로 분리했다.
"""

from datetime import date, datetime, timedelta

from app.services.alerts import ALERT_COOLDOWN, should_send
from app.services.collection_health import (
    NATIONAL_LAG_ALERT_DAYS,
    is_national_stalled,
)

NOW = datetime(2026, 12, 9, 12, 0)


# ── 쿨다운 ────────────────────────────────────────────────────────

def test_first_alert_always_sends() -> None:
    assert should_send(None, NOW) is True


def test_within_cooldown_is_blocked() -> None:
    assert should_send(NOW - timedelta(hours=1), NOW) is False


def test_after_cooldown_sends_again() -> None:
    assert should_send(NOW - ALERT_COOLDOWN, NOW) is True


# ── 전국 평균 정지 ────────────────────────────────────────────────

def test_normal_lag_is_not_stalled() -> None:
    """평소 전국은 지역보다 0~2일 뒤처진다 — 정상이다."""
    assert is_national_stalled(date(2026, 12, 5), date(2026, 12, 7)) is False


def test_long_lag_is_stalled() -> None:
    """2026-12-01에 전국만 멈추고 지역은 12-07까지 들어온 실제 상황."""
    assert is_national_stalled(date(2026, 12, 1), date(2026, 12, 7)) is True


def test_threshold_boundary() -> None:
    base = date(2026, 12, 1)
    assert is_national_stalled(base, base + timedelta(days=NATIONAL_LAG_ALERT_DAYS)) is True
    assert is_national_stalled(base, base + timedelta(days=NATIONAL_LAG_ALERT_DAYS - 1)) is False


def test_missing_dates_are_not_judged() -> None:
    """데이터가 아예 없는 건 다른 문제다 — 여기서 판단하지 않는다."""
    assert is_national_stalled(None, date(2026, 12, 7)) is False
    assert is_national_stalled(date(2026, 12, 1), None) is False
    assert is_national_stalled(None, None) is False


def test_national_ahead_of_regional_is_not_stalled() -> None:
    assert is_national_stalled(date(2026, 12, 7), date(2026, 12, 1)) is False
