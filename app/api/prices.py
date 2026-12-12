from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database import get_db
from app.schemas.price import BatchPricesResponse, PriceHistoryResponse, PricesTodayResponse
from app.services.basket_service import MAX_BATCH_CODES, get_batch_prices, parse_qty
from app.services.price_service import get_item_history, get_today_prices
from app.services.regions import normalize_region

router = APIRouter(prefix="/api/prices", tags=["prices"])


@router.get("/today", response_model=PricesTodayResponse)
def today_prices(region: str = "", db: Session = Depends(get_db)):
    return get_today_prices(db, region_code=normalize_region(region))


# /{item_code}/history 보다 먼저 선언해야 "batch"가 품목 코드로 잡히지 않는다
@router.get("/batch", response_model=BatchPricesResponse)
def batch_prices(
    codes: str = "", region: str = "", qty: str = "", db: Session = Depends(get_db)
):
    """관심 품목 여러 개를 한 번에 조회. codes는 쉼표로 구분, 최대 30개.

    모르는 code는 404가 아니라 unknown_codes로 돌려준다 — 장바구니에 단종된
    품목이 하나 섞였다고 화면 전체가 실패하면 안 된다.

    qty는 `"code:개수"`를 쉼표로 이은 형태(`tomato:2,onion:3`). 생략하면 전부 1.
    codes와 따로 받는 이유: 수량이 없던 시절의 요청(codes만)도 그대로 돌아야 한다.
    """
    return get_batch_prices(
        db,
        codes=codes.split(",")[: MAX_BATCH_CODES * 2],  # 쉼표 폭탄 방지
        region_code=normalize_region(region),
        qty=parse_qty(qty),
    )


@router.get("/{item_code}/history", response_model=PriceHistoryResponse)
def item_history(item_code: str, days: int = 30, region: str = "", db: Session = Depends(get_db)):
    result = get_item_history(db, item_code, days, region_code=normalize_region(region))
    if result is None:
        raise HTTPException(status_code=404, detail="품목을 찾을 수 없습니다")
    return result
