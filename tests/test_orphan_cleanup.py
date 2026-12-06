"""고아 행 자가 교정 — 우리 품종을 조사하지 않는 지역의 잔재를 지우는지 검사.

엄격 매칭(2123366)은 새로 틀린 값이 들어오는 건 막지만, 그 전에 저장된 행은
손대지 않았다. 고양의 "고등어"에 수입산(염장) 1손 14,900원이 남아 있었다 —
실제 국산 신선냉장은 4,900원대다. 날짜가 최신이라 freshness로도 안 걸린다.
"""

from datetime import date

from app.scheduler.price_collector import (
    _REGIONAL_DEEP_LOOKBACK_DAYS,
    _REGIONAL_LOOKBACK_DAYS,
    _delete_regional_row,
)


class FakeResult:
    rowcount = 1


class FakeDB:
    """실행된 statement를 붙잡아 두는 최소 스텁."""

    def __init__(self) -> None:
        self.statements: list = []

    def execute(self, stmt):
        self.statements.append(stmt)
        return FakeResult()


def test_delete_targets_exactly_one_item_region_date() -> None:
    db = FakeDB()
    gone = _delete_regional_row(db, item_id=7, region_code="3138", recorded_date=date(2026, 12, 1))

    assert gone == 1
    assert len(db.statements) == 1
    compiled = db.statements[0].compile()
    params = compiled.params

    # DELETE이고, 세 조건이 모두 바인딩돼 있어야 한다 — 하나라도 빠지면 과삭제다
    assert "DELETE" in str(compiled).upper()
    assert 7 in params.values()
    assert "3138" in params.values()
    assert date(2026, 12, 1) in params.values()


def test_delete_does_not_touch_national_rows_by_default() -> None:
    """전국 행(region_code='')은 이 경로로 지워지지 않는다 — 지역 코드가 조건에 있다."""
    db = FakeDB()
    _delete_regional_row(db, item_id=7, region_code="3138", recorded_date=date(2026, 12, 1))
    compiled = db.statements[0].compile()
    assert "" not in [v for k, v in compiled.params.items() if "region" in k]


def test_deep_lookback_is_wider_than_daily() -> None:
    """5일 창만으로는 그 밖으로 밀려난 오염을 영원히 못 잡는다."""
    assert _REGIONAL_DEEP_LOOKBACK_DAYS > _REGIONAL_LOOKBACK_DAYS
    # stale 기준(31일)보다 넓어야, '오래된 가격'으로 표시되는 구간까지 훑는다
    assert _REGIONAL_DEEP_LOOKBACK_DAYS > 31
