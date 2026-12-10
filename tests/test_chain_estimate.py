"""연쇄 추정 — 전국 평균 공백을 지역 변화율로 메운다.

공공데이터포털은 전국 평균과 지역별을 다른 엔드포인트로 준다. 2026-12-01 이후
지역은 매일 들어오는데 전국만 멈춰서, 홈 기본값이 열흘 전 가격을 보여줬다.

**직전 공식값 × (오늘 지역평균 ÷ 그날 지역평균)**. 전국은 가중평균, 우리는
단순평균이라 수준이 다른데 비율로 쓰면 그 차이가 약분된다.
"""

from datetime import date, timedelta

from app.services.price_service import (
    ANCHOR_MATCH_WINDOW_DAYS,
    MAX_ANCHOR_AGE_DAYS,
    chain_estimate_point,
    is_chain_estimate_broken,
)

ANCHOR = date(2026, 12, 1)


def series(*pairs: tuple[date, float], regions: int = 20):
    return [(d, p, regions) for d, p in pairs]


def test_applies_regional_change_to_official_level() -> None:
    """지역이 10% 오르면 공식 수준에도 10%를 적용한다."""
    s = series((ANCHOR, 1000.0), (ANCHOR + timedelta(days=9), 1100.0))
    est, latest, n = chain_estimate_point(2100.0, ANCHOR, s)
    assert round(est) == 2310          # 2100 × 1.10
    assert latest == ANCHOR + timedelta(days=9)
    assert n == 20


def test_level_difference_cancels_out() -> None:
    """지역평균이 전국보다 20% 높아도, 변화가 없으면 추정도 그대로다."""
    s = series((ANCHOR, 1200.0), (ANCHOR + timedelta(days=5), 1200.0))
    est, _, _ = chain_estimate_point(1000.0, ANCHOR, s)
    assert round(est) == 1000


def test_no_newer_regional_data_returns_none() -> None:
    """메울 공백이 없으면 추정하지 않는다."""
    s = series((ANCHOR - timedelta(days=2), 1000.0), (ANCHOR, 1100.0))
    assert chain_estimate_point(2100.0, ANCHOR, s) is None


def test_anchor_too_old_returns_none() -> None:
    """검증 범위(30일)를 벗어나면 드리프트를 보증할 수 없다."""
    far = ANCHOR + timedelta(days=MAX_ANCHOR_AGE_DAYS + 1)
    s = series((ANCHOR, 1000.0), (far, 1100.0))
    assert chain_estimate_point(2100.0, ANCHOR, s) is None


def test_anchor_within_age_limit_works() -> None:
    edge = ANCHOR + timedelta(days=MAX_ANCHOR_AGE_DAYS)
    s = series((ANCHOR, 1000.0), (edge, 1100.0))
    assert chain_estimate_point(2100.0, ANCHOR, s) is not None


def test_nearby_anchor_date_is_accepted() -> None:
    """기준일에 지역 조사가 없으면 며칠 내 가장 가까운 날을 쓴다."""
    near = ANCHOR - timedelta(days=ANCHOR_MATCH_WINDOW_DAYS)
    s = series((near, 1000.0), (ANCHOR + timedelta(days=8), 1200.0))
    est, _, _ = chain_estimate_point(1000.0, ANCHOR, s)
    assert round(est) == 1200


def test_anchor_too_far_from_any_survey_returns_none() -> None:
    far_before = ANCHOR - timedelta(days=ANCHOR_MATCH_WINDOW_DAYS + 5)
    s = series((far_before, 1000.0), (ANCHOR + timedelta(days=8), 1200.0))
    assert chain_estimate_point(1000.0, ANCHOR, s) is None


def test_empty_series_returns_none() -> None:
    assert chain_estimate_point(1000.0, ANCHOR, []) is None


def test_zero_anchor_price_returns_none() -> None:
    s = series((ANCHOR, 1000.0), (ANCHOR + timedelta(days=5), 1100.0))
    assert chain_estimate_point(0.0, ANCHOR, s) is None


def test_zero_regional_price_returns_none() -> None:
    """0으로 나누지 않는다."""
    s = series((ANCHOR, 0.0), (ANCHOR + timedelta(days=5), 1100.0))
    assert chain_estimate_point(1000.0, ANCHOR, s) is None


def test_real_case_onion() -> None:
    """2026-12 실제: 전국 양파 2,100원(12-01)이 10일째 멈춤.
    서울 등 지역은 12-09까지 들어왔다."""
    s = series((date(2026, 12, 1), 2210.0), (date(2026, 12, 9), 2380.0))
    est, latest, _ = chain_estimate_point(2100.0, date(2026, 12, 1), s)
    assert latest == date(2026, 12, 9)
    assert 2200 < est < 2300   # 약 +7.7%


# ── 자가 채점 ─────────────────────────────────────────────────────

def test_few_bad_items_do_not_alert() -> None:
    """몇 품목이 튀는 건 늘 있다 — 그걸로 알리면 소음이 된다."""
    errors = [("a", 13.2), ("b", 7.3)] + [(f"x{i}", 1.5) for i in range(47)]
    assert is_chain_estimate_broken(errors) is False


def test_widespread_error_alerts() -> None:
    """2026-12-10 실측은 49종 중 5종(10%)이 5% 초과 — 정상 범위였다.
    절반이 넘어가면 연쇄 가정 자체가 깨진 것이다."""
    errors = [(f"x{i}", 9.0) for i in range(25)] + [(f"y{i}", 1.0) for i in range(25)]
    assert is_chain_estimate_broken(errors) is True


def test_empty_scoring_does_not_alert() -> None:
    assert is_chain_estimate_broken([]) is False


def test_real_distribution_2026_12_10() -> None:
    """실측 분포: 49종, 중앙 1.68%, 5% 초과 5종 → 경보 없음."""
    errors = [("spanish_mackerel", 13.2), ("zucchini", 7.3), ("grape_shine", 7.1),
              ("onion", 6.7), ("hairtail", 6.5)] + [(f"ok{i}", 1.7) for i in range(44)]
    assert is_chain_estimate_broken(errors) is False
