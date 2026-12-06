"""헤더 조사일 라벨 — 상시 켜지던 "일부 품목 조사 지연"을 대체한다.

전국 평균은 축산만 매일 공표되고 나머지는 주 단위라, fresh(0~3일) 80% 조건은
거의 영원히 거짓이었다. 경고가 상시로 켜져 정보가 아니라 소음이 됐다.
"""

from datetime import date, timedelta

from app.schemas.price import PriceItem
from app.services.freshness import get_freshness
from app.services.home_picks import survey_basis

TODAY = date(2026, 12, 6)


def make(code: str, days_old: int) -> PriceItem:
    rec = TODAY - timedelta(days=days_old)
    return PriceItem(
        item_id=abs(hash(code)) % 9999, code=code, name=code, category="채소", unit="1kg",
        price=1000.0, recorded_date=rec, change_7d=None, change_30d=None, change_avg=None,
        freshness=get_freshness(rec, TODAY), days_since=days_old,
    )


def test_uses_mode_not_max() -> None:
    """축산 9종이 매일 들어와도, 화면의 다수인 12/1을 기준으로 말해야 한다."""
    items = [make(f"v{i}", 5) for i in range(48)] + [make(f"m{i}", 1) for i in range(9)]
    label, warn = survey_basis(items, TODAY)
    assert label == "대부분 12/1 조사 기준"
    assert warn is False


def test_today_needs_no_label() -> None:
    assert survey_basis([make("a", 0) for _ in range(5)], TODAY) == (None, False)


def test_yesterday_label() -> None:
    label, warn = survey_basis([make("a", 1) for _ in range(5)], TODAY)
    assert label == "어제 조사 기준"
    assert warn is False


def test_real_delay_still_warns() -> None:
    """14일 넘게 밀리면 소스 주기가 아니라 진짜 이상이다."""
    label, warn = survey_basis([make("a", 20) for _ in range(5)], TODAY)
    assert warn is True
    assert "조사 지연" in label


def test_stale_items_do_not_set_the_basis() -> None:
    """비시즌 stale 품목이 기준일을 끌어내리면 안 된다."""
    items = [make("fresh_one", 2)] + [make(f"old{i}", 200) for i in range(10)]
    label, warn = survey_basis(items, TODAY)
    assert warn is False
    assert "12/4" in label


def test_empty_items() -> None:
    assert survey_basis([], TODAY) == (None, False)


def test_tie_prefers_more_recent_date() -> None:
    items = [make("a", 5), make("b", 1)]
    label, _ = survey_basis(items, TODAY)
    assert label == "어제 조사 기준"
