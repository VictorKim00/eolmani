"""
장바구니(관심 품목) 조회.

홈의 전체 목록과 달리, 사용자가 담은 품목만 한 번에 묶어 돌려준다.
브라우저가 localStorage에 담은 code 목록을 그대로 보내면 되도록 설계했다.

price_service가 아니라 별도 모듈인 이유: price_cache가 price_service를
임포트하므로, 캐시를 쓰는 조회는 바깥에 둬야 순환 임포트가 안 생긴다.
"""

from sqlalchemy.orm import Session

from app.schemas.price import BatchPriceItem, BatchPricesResponse
from app.services.price_cache import get_today_prices_cached
from app.services.signal_service import compute_signal
# ── 장바구니 batch 조회 ───────────────────────────────────────────

# 장바구니는 한 화면에 보여주는 목록이다. 많아야 수십 개고, 상한이 없으면
# 쿼리스트링 하나로 전 품목을 반복 조회하게 만들 수 있다.
MAX_BATCH_CODES = 30


def get_batch_prices(db: Session, codes: list[str], region_code: str = "") -> BatchPricesResponse:
    """관심 품목 여러 개의 현재 상태를 한 번에 반환.

    지역을 고르면 그 지역 가격과 함께 전국 평균 대비 몇 %인지도 준다 —
    "우리 동네가 싼가"가 장바구니의 핵심 질문이기 때문이다.
    """
    wanted = list(dict.fromkeys(c.strip() for c in codes if c.strip()))[:MAX_BATCH_CODES]
    if not wanted:
        return BatchPricesResponse(region_code=region_code, count=0, items=[], unknown_codes=[])

    regional = {i.code: i for i in get_today_prices_cached(db, region_code).items}
    national = (
        {i.code: i for i in get_today_prices_cached(db, "").items}
        if region_code
        else regional
    )

    items: list[BatchPriceItem] = []
    unknown: list[str] = []
    for code in wanted:
        item = regional.get(code)
        if item is None:
            unknown.append(code)
            continue

        nat = national.get(code)
        nat_price = nat.price if (region_code and nat) else None
        vs_nat = (
            round((item.price - nat_price) / nat_price * 100, 1)
            if nat_price
            else None
        )

        items.append(BatchPriceItem(
            code=item.code,
            name=item.name,
            unit=item.unit,
            price=item.price,
            signal=compute_signal(item.change_avg, item.change_30d, item.change_7d, item.freshness),
            freshness=item.freshness,
            last_date=item.recorded_date,
            days_since=item.days_since,
            vs_last_year_pct=item.change_avg,
            change_7d_pct=item.change_7d,
            national_price=nat_price,
            region_vs_national_pct=vs_nat,
            price_source=item.price_source,
            source_region_count=item.source_region_count,
        ))

    return BatchPricesResponse(
        region_code=region_code,
        count=len(items),
        items=items,
        unknown_codes=unknown,
    )
