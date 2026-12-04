"""요청 기반 자가 치유의 점검 주기 판정 테스트."""

from datetime import datetime, timedelta

import pytest

from app.services.freshness import KST
from app.services.self_heal import CHECK_INTERVAL, should_check

NOW = datetime(2026, 12, 4, 9, 0, tzinfo=KST)


def test_first_request_checks_immediately() -> None:
    """부팅 직후 첫 요청에서 바로 점검한다 — lifespan 캐치업이 실패했을 수도 있다."""
    assert should_check(None, NOW) is True


@pytest.mark.parametrize("minutes", [0, 1, 9])
def test_skips_within_interval(minutes: int) -> None:
    """점검 주기 안의 요청은 DB를 건드리지 않고 즉시 리턴한다."""
    assert should_check(NOW - timedelta(minutes=minutes), NOW) is False


@pytest.mark.parametrize("minutes", [10, 11, 120])
def test_checks_after_interval(minutes: int) -> None:
    assert should_check(NOW - timedelta(minutes=minutes), NOW) is True


def test_interval_is_frequent_enough_to_matter() -> None:
    """수집 정체 임계값(14시간)보다 훨씬 촘촘해야 복구가 제때 일어난다."""
    assert CHECK_INTERVAL <= timedelta(minutes=30)
