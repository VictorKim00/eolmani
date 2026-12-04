"""
누적 수집 데이터 기반 월별 가격 비교.
품목별로 '이번 달이 우리가 모은 기간의 평균 대비 얼마나 싼지/비싼지'를 계산한다.

⚠ 이건 "평년"도 "연평균"도 아니다. 우리 DB가 담고 있는 기간의 평균일 뿐이다.
계절을 한 바퀴(365일) 돌지 못한 데이터로 "이 달은 싼 달"이라고 말하면,
봄·여름만 모인 평균과 겨울을 비교하는 꼴이 된다 — 그래서 아래 가드를 둔다.
"""

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.item import Item
from app.models.price_history import PriceHistory

# 계절 한 바퀴를 못 돈 데이터로는 월 비교를 하지 않는다
MIN_HISTORY_DAYS = 365
# 해당 월 표본이 이만큼은 돼야 평균이라 부를 수 있다
MIN_MONTH_DAYS = 10


def has_enough_history(span_days: int | None, month_days: int) -> bool:
    """월 비교를 보여줘도 되는지 (순수 함수)."""
    if span_days is None:
        return False
    return span_days >= MIN_HISTORY_DAYS and month_days >= MIN_MONTH_DAYS


def comparison_label(pct_diff: float) -> str:
    """조사 기간 평균 대비 문구. '역사적으로'처럼 단언하지 않는다."""
    if pct_diff <= -8:
        return f"조사 기간 평균보다 많이 저렴 ({pct_diff:+.0f}%)"
    if pct_diff <= -3:
        return f"조사 기간 평균보다 저렴한 편 ({pct_diff:+.0f}%)"
    if pct_diff >= 8:
        return f"조사 기간 평균보다 많이 비쌈 ({pct_diff:+.0f}%)"
    if pct_diff >= 3:
        return f"조사 기간 평균보다 비싼 편 ({pct_diff:+.0f}%)"
    return f"조사 기간 평균과 비슷 ({pct_diff:+.0f}%)"


def get_month_vs_annual(db: Session, item_code: str, month: int) -> dict | None:
    """
    해당 품목의 특정 월 평균가 vs 전체 조사 기간 평균가 비교.
    반환: {month_avg, annual_avg, pct_diff, label, data_days, span_from, span_to}
    수집 기간이 1년 미만이거나 해당 월 표본이 10일 미만이면 None.
    """
    item = db.execute(select(Item).where(Item.code == item_code)).scalar_one_or_none()
    if item is None:
        return None

    # 월별 통계는 항상 전국 평균(region_code='') 기준 — 표본 일관성 유지
    # 특정 월 평균가 (모든 연도 합산)
    month_avg = db.execute(
        select(func.avg(PriceHistory.price))
        .where(PriceHistory.item_id == item.id)
        .where(PriceHistory.source == "kamis")
        .where(PriceHistory.region_code == "")
        .where(func.extract("month", PriceHistory.recorded_date) == month)
    ).scalar()

    # 특정 월 데이터 수
    month_days = db.execute(
        select(func.count(PriceHistory.id))
        .where(PriceHistory.item_id == item.id)
        .where(PriceHistory.source == "kamis")
        .where(PriceHistory.region_code == "")
        .where(func.extract("month", PriceHistory.recorded_date) == month)
    ).scalar() or 0

    # 연간 전체 평균가
    annual_avg = db.execute(
        select(func.avg(PriceHistory.price))
        .where(PriceHistory.item_id == item.id)
        .where(PriceHistory.source == "kamis")
        .where(PriceHistory.region_code == "")
    ).scalar()

    # 수집 기간 (계절 한 바퀴를 돌았는지 확인용)
    span = db.execute(
        select(
            func.min(PriceHistory.recorded_date),
            func.max(PriceHistory.recorded_date),
        )
        .where(PriceHistory.item_id == item.id)
        .where(PriceHistory.source == "kamis")
        .where(PriceHistory.region_code == "")
    ).one()
    span_from, span_to = span
    span_days = (span_to - span_from).days if span_from and span_to else None

    if month_avg is None or annual_avg is None:
        return None
    if not has_enough_history(span_days, month_days):
        return None

    month_avg = float(month_avg)
    annual_avg = float(annual_avg)
    pct_diff = round((month_avg - annual_avg) / annual_avg * 100, 1)

    return {
        "month_avg": month_avg,
        "annual_avg": annual_avg,
        "pct_diff": pct_diff,
        "label": comparison_label(pct_diff),
        "data_days": month_days,
        "span_from": span_from,
        "span_to": span_to,
        "span_days": span_days,
    }


def enrich_season_picks(db: Session, picks: list[dict], month: int) -> list[dict]:
    """
    시즌 picks에 실제 월별 통계를 붙여 반환.
    item_code가 있는 품목만 통계 추가, 없으면 그대로.
    """
    for pick in picks:
        code = pick.get("item_code")
        if not code:
            continue
        stats = get_month_vs_annual(db, code, month)
        pick["stats"] = stats  # None이면 아직 데이터 부족

    return picks
