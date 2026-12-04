"""운영 알림 쿨다운 테스트.

4중 자동 복구가 한두 번의 실패를 메우므로, 매 실패마다 알리면 소음이 된다.
같은 장애가 이어질 때 6시간에 한 번으로 묶는다.
"""

from datetime import datetime, timedelta

import pytest

from app.services.alerts import ALERT_COOLDOWN, REQUEST_TIMEOUT, should_send
from app.services.freshness import KST

NOW = datetime(2026, 12, 5, 9, 0, tzinfo=KST)


def test_first_alert_is_sent() -> None:
    assert should_send(None, NOW) is True


@pytest.mark.parametrize("hours", [0, 1, 5.9])
def test_repeat_within_cooldown_is_suppressed(hours: float) -> None:
    assert should_send(NOW - timedelta(hours=hours), NOW) is False


@pytest.mark.parametrize("hours", [6, 7, 48])
def test_alert_resumes_after_cooldown(hours: float) -> None:
    assert should_send(NOW - timedelta(hours=hours), NOW) is True


def test_cooldown_is_long_enough_to_not_spam() -> None:
    """30분마다 도는 워치독이 매번 알리면 하루 48통이 된다."""
    assert ALERT_COOLDOWN >= timedelta(hours=1)


def test_timeout_is_short() -> None:
    """알림 전송이 수집을 붙잡고 있으면 안 된다."""
    assert REQUEST_TIMEOUT <= 10.0
