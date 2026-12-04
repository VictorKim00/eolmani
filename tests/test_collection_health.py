"""수집 정체 판정 규칙 테스트 (DB 없이 순수 함수만)."""

from datetime import datetime, timedelta

import pytest

from app.services.collection_health import (
    STALL_AFTER,
    UNHEALTHY_AFTER,
    is_stalled_since,
)
from app.services.freshness import KST

NOW = datetime(2026, 12, 4, 9, 0, tzinfo=KST)


def test_no_success_record_counts_as_stalled() -> None:
    """기록이 아예 없으면(첫 배포·테이블 비어 있음) 정체로 보고 복구를 시도한다."""
    assert is_stalled_since(None, NOW) is True


@pytest.mark.parametrize("hours", [0, 1, 13, 13.9])
def test_recent_success_is_healthy(hours: float) -> None:
    assert is_stalled_since(NOW - timedelta(hours=hours), NOW) is False


@pytest.mark.parametrize("hours", [14.1, 24, 72])
def test_old_success_is_stalled(hours: float) -> None:
    assert is_stalled_since(NOW - timedelta(hours=hours), NOW) is True


def test_stall_threshold_covers_one_missed_run() -> None:
    """06:00·15:00 하루 두 번이므로, 한 번 놓친 걸 잡으려면 임계값이 14시간 이하여야 한다."""
    assert STALL_AFTER <= timedelta(hours=14)
    assert UNHEALTHY_AFTER > STALL_AFTER


def test_unhealthy_threshold_is_looser_than_stall() -> None:
    """자가 복구(14h)를 먼저 시도하고, 그래도 안 되면(36h) 외부 알림이 뜬다."""
    last_ok = NOW - timedelta(hours=20)
    assert is_stalled_since(last_ok, NOW, STALL_AFTER) is True       # 복구 시도
    assert is_stalled_since(last_ok, NOW, UNHEALTHY_AFTER) is False  # 아직 503 아님
