"""월 비교 통계의 노출 조건과 문구 검사.

공공데이터포털 API에는 평년(여러 해 평균) 필드가 없고, 우리 DB도 2026-03-31
부터 쌓였다. 계절을 한 바퀴 돌지 못한 평균으로 "역사적으로 저렴한 달"이라고
단언하면, 봄·여름만 모인 평균과 겨울을 비교하는 꼴이 된다.
"""

import pytest

from app.services.price_stats_service import (
    MIN_HISTORY_DAYS,
    MIN_MONTH_DAYS,
    comparison_label,
    has_enough_history,
)


@pytest.mark.parametrize(
    ("span_days", "month_days", "expected"),
    [
        (None, 30, False),                       # 데이터 없음
        (240, 30, False),                        # 8개월 — 겨울이 없다
        (MIN_HISTORY_DAYS - 1, 30, False),       # 경계 직전
        (MIN_HISTORY_DAYS, MIN_MONTH_DAYS, True),  # 경계
        (730, 30, True),                         # 2년
        (730, MIN_MONTH_DAYS - 1, False),        # 기간은 충분하나 그 달 표본이 부족
    ],
)
def test_history_guard(span_days, month_days, expected) -> None:
    assert has_enough_history(span_days, month_days) is expected


def test_guard_requires_a_full_season_cycle() -> None:
    """임계값이 1년 미만으로 느슨해지면 계절 편향이 다시 생긴다."""
    assert MIN_HISTORY_DAYS >= 365


@pytest.mark.parametrize("pct", [-20, -8, -5, -3, 0, 3, 5, 8, 20])
def test_label_never_overstates(pct: float) -> None:
    """근거는 '조사 기간 평균'까지만 말한다 — 평년·역사·연평균은 우리 데이터가 아니다."""
    label = comparison_label(pct)
    assert "조사 기간 평균" in label
    for forbidden in ("역사적", "평년", "연평균"):
        assert forbidden not in label


@pytest.mark.parametrize(
    ("pct", "needle"),
    [(-12, "많이 저렴"), (-5, "저렴한 편"), (0, "비슷"), (5, "비싼 편"), (12, "많이 비쌈")],
)
def test_label_direction(pct: float, needle: str) -> None:
    assert needle in comparison_label(pct)
