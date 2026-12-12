"""
장바구니(관심 품목) 조회.

홈의 전체 목록과 달리, 사용자가 담은 품목만 한 번에 묶어 돌려준다.
브라우저가 localStorage에 담은 code 목록을 그대로 보내면 되도록 설계했다.

price_service가 아니라 별도 모듈인 이유: price_cache가 price_service를
임포트하므로, 캐시를 쓰는 조회는 바깥에 둬야 순환 임포트가 안 생긴다.
"""

from sqlalchemy.orm import Session

from app.schemas.price import BasketSavings, BatchPriceItem, BatchPricesResponse
from app.services.freshness import is_judgeable
from app.services.price_cache import get_today_prices_cached
from app.services.signal_service import compute_signal
# ── 장바구니 batch 조회 ───────────────────────────────────────────

# 장바구니는 한 화면에 보여주는 목록이다. 많아야 수십 개고, 상한이 없으면
# 쿼리스트링 하나로 전 품목을 반복 조회하게 만들 수 있다.
MAX_BATCH_CODES = 30

# 수량 상한. "1단위 × 개수"라 99개면 이미 비현실적이고, 상한이 없으면
# 쿼리스트링으로 절약액을 임의의 숫자로 부풀릴 수 있다.
MAX_QTY = 99


def parse_qty(raw: str) -> dict[str, int]:
    """`"tomato:2,onion:3"` → `{"tomato": 2, "onion": 3}`.

    수량은 localStorage에 있으니 서버가 모른다 — 요청으로 받는다. 깨진 토큰은
    버리고 넘어간다(저장값이 상한다고 장바구니 전체가 실패하면 안 된다).
    """
    out: dict[str, int] = {}
    for token in raw.split(",")[: MAX_BATCH_CODES * 2]:
        code, _, num = token.partition(":")
        code = code.strip()
        if not code or not num.strip().isdigit():
            continue
        out[code] = max(1, min(int(num), MAX_QTY))
    return out


def summarize_basket(items: list[BatchPriceItem]) -> BasketSavings | None:
    """담은 품목의 "작년 이맘때 → 지금" 합산.

    단위 변환은 하지 않는다 — 수량은 **KAMIS 기본 단위 × 개수**다(1kg × 2).
    합산에서 빼는 품목:
      - stale (오래된 가격으로 "얼마 아꼈다"를 말할 수 없다)
      - 작년 자료가 없는 품목 (비교 기준이 없다)
    둘 다 excluded로 세서 화면이 "N개 제외"를 말할 수 있게 한다.

    합산할 게 하나도 없으면 None — 0원은 "아낀 게 없다"로 읽히기 때문이다.
    """
    baseline = current = 0.0
    counted = excluded = 0
    for it in items:
        usable = (
            is_judgeable(it.freshness)
            and it.price > 0
            and it.last_year_price is not None
            and it.last_year_price > 0
        )
        if not usable:
            excluded += 1
            continue
        counted += 1
        baseline += it.last_year_price * it.qty
        current += it.price * it.qty

    if not counted:
        return None

    # 연쇄 추정은 소수점을 만든다(4838.54...). 원 단위로 떨어뜨려 넘긴다.
    baseline, current = round(baseline), round(current)
    return BasketSavings(
        baseline_total=baseline,
        current_total=current,
        diff=baseline - current,
        counted=counted,
        excluded=excluded,
    )


def get_batch_prices(
    db: Session,
    codes: list[str],
    region_code: str = "",
    qty: dict[str, int] | None = None,
) -> BatchPricesResponse:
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
            last_year_price=item.avg_year_price,
            qty=(qty or {}).get(code, 1),
        ))

    return BatchPricesResponse(
        region_code=region_code,
        count=len(items),
        items=items,
        savings=summarize_basket(items),
        unknown_codes=unknown,
    )
