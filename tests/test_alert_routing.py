"""알림 라우팅 — 종류별 쿨다운과 전국 평균 정지 감지.

전역 쿨다운 하나로 두면 품종 경고가 울린 뒤 6시간 동안 수집 장애 알림이 막힌다.
정작 중요한 알림이 조용히 삼켜지는 구조라 종류별로 분리했다.
"""

from datetime import datetime, timedelta

from app.services.alerts import ALERT_COOLDOWN, should_send
from app.services.collection_health import is_national_stalled

NOW = datetime(2026, 12, 9, 12, 0)


# ── 쿨다운 ────────────────────────────────────────────────────────

def test_first_alert_always_sends() -> None:
    assert should_send(None, NOW) is True


def test_within_cooldown_is_blocked() -> None:
    assert should_send(NOW - timedelta(hours=1), NOW) is False


def test_after_cooldown_sends_again() -> None:
    assert should_send(NOW - ALERT_COOLDOWN, NOW) is True


# ── 전국 평균 정지 ────────────────────────────────────────────────

def test_few_lagging_items_is_not_stalled() -> None:
    """품목 몇 개가 비시즌으로 뒤처지는 건 정상이다."""
    assert is_national_stalled(lagging=3, comparable=60) is False


def test_majority_lagging_is_stalled() -> None:
    """2026-12 실제 상황: 67종 중 49종이 12-01에 멈췄다."""
    assert is_national_stalled(lagging=49, comparable=60) is True


def test_ratio_boundary() -> None:
    assert is_national_stalled(lagging=30, comparable=100, min_ratio=0.3) is True
    assert is_national_stalled(lagging=29, comparable=100, min_ratio=0.3) is False


def test_no_comparable_items_is_not_judged() -> None:
    """비교할 게 없으면 판단하지 않는다 — 데이터 없음은 다른 문제다."""
    assert is_national_stalled(lagging=0, comparable=0) is False


def test_max_based_check_would_have_missed_it() -> None:
    """회귀 방지: 축산 11종이 매일 들어와 전체 max는 늘 최신이었다.

    처음 구현이 max(전국) vs max(지역)이라 49종이 멈춰도 0일 차이로 보였고,
    감지기가 조용히 아무 일도 하지 않았다. 품목별 비교라야 잡힌다.
    """
    daily_items, stalled_items = 11, 49
    comparable = daily_items + stalled_items
    assert is_national_stalled(lagging=stalled_items, comparable=comparable) is True


# ── 상태 변화 알림 ────────────────────────────────────────────────

class _FakeDB:
    """national_lag_stats를 대신해 고정값을 돌려주기 위한 자리표시자."""


def test_national_lag_alerts_only_on_state_change(monkeypatch) -> None:
    """공표가 몇 주 멈춰도 알림은 시작·해소 두 번뿐이어야 한다.

    매 수집마다 알리면 6시간마다 같은 말이 반복된다 — 상시로 켜진 경고는
    정보가 아니라 소음이고, 진짜 변화가 생겨도 무시하게 된다.
    """
    import asyncio

    from app.scheduler import price_collector as pc

    sent: list[str] = []

    async def fake_notify(message, key="default", force=False):
        sent.append(key)
        return True

    stats = {"v": (50, 64, 8)}   # 정지 상태
    monkeypatch.setattr(pc, "notify", fake_notify)
    monkeypatch.setattr(pc, "national_lag_stats", lambda db: stats["v"])
    pc.reset_national_lag_state()

    db = _FakeDB()
    asyncio.run(pc._report_national_lag(db))   # 정지 시작 → 알림
    asyncio.run(pc._report_national_lag(db))   # 계속 정지 → 조용
    asyncio.run(pc._report_national_lag(db))   # 계속 정지 → 조용
    assert sent == ["national_lag"]

    stats["v"] = (2, 64, 0)                    # 공표 재개
    asyncio.run(pc._report_national_lag(db))   # 해소 → 복구 알림
    asyncio.run(pc._report_national_lag(db))   # 계속 정상 → 조용
    assert sent == ["national_lag", "national_lag_recovered"]


def test_healthy_start_does_not_alert(monkeypatch) -> None:
    """정상 상태로 기동하면 아무 말도 하지 않는다."""
    import asyncio

    from app.scheduler import price_collector as pc

    sent: list[str] = []

    async def fake_notify(message, key="default", force=False):
        sent.append(key)
        return True

    monkeypatch.setattr(pc, "notify", fake_notify)
    monkeypatch.setattr(pc, "national_lag_stats", lambda db: (1, 64, 0))
    pc.reset_national_lag_state()

    asyncio.run(pc._report_national_lag(_FakeDB()))
    assert sent == []
