from datetime import date

from pydantic import BaseModel


class PriceItem(BaseModel):
    item_id: int
    code: str
    name: str
    category: str
    unit: str
    price: float
    recorded_date: date
    change_7d: float | None    # 7일 변동률 (%)
    change_30d: float | None   # 30일 변동률 (%)
    change_avg: float | None   # 작년 같은 날(yy1_bfr_prc) 대비 변동률 (%)
    group_code: str | None = None
    variant_label: str | None = None
    sort_order: int = 0
    vs_nation: float | None = None  # 전국 평균 대비 % (지역 선택 시)
    # 쿠팡 파트너스 추적 URL. 홈 카드에서 이 필드를 참조하는데 스키마에 없어서
    # Jinja가 Undefined(=falsy)로 평가 → 항상 검색 URL 폴백으로 새던 버그가 있었다.
    coupang_url: str | None = None
    # 가격 신선도. recorded_date 기준으로 계산 — stale이면 신호를 내지 않는다.
    freshness: str = "fresh"
    days_since: int | None = None
    # 신호 근거 표시용 — change_avg(%)만으로는 "작년 이맘때 6,500원"을 보여줄 수 없다
    avg_year_price: float | None = None
    # "national" = 공공데이터포털이 준 전국 평균
    # "regional_avg" = 전국 평균이 공표되지 않아 조사 지역 가격을 우리가 평균 낸 값.
    #   라벨을 구분해야 한다 — 공식 전국 평균과 산출 방식이 다르다.
    price_source: str = "national"
    source_region_count: int | None = None

    model_config = {"from_attributes": True}


class PricesTodayResponse(BaseModel):
    date: date
    region_code: str = ""
    count: int
    items: list[PriceItem]


class PriceHistoryPoint(BaseModel):
    date: date
    price: float


class PriceHistoryResponse(BaseModel):
    item_code: str
    item_name: str
    unit: str
    category: str
    current_price: float
    avg_year_price: float | None
    change_7d: float | None
    change_30d: float | None
    change_avg: float | None
    points: list[PriceHistoryPoint]
    coupang_url: str | None = None
    last_date: date | None = None   # 해당 지역 마지막 조사일
    freshness: str = "fresh"
    days_since: int | None = None
    price_source: str = "national"      # national | regional_avg
    source_region_count: int | None = None


class BatchPriceItem(BaseModel):
    """장바구니(관심 품목) 한 줄에 필요한 최소 정보."""

    code: str
    name: str
    unit: str
    price: float
    signal: str | None            # green | yellow | red | None(판단 보류)
    freshness: str
    last_date: date
    days_since: int | None
    # 기준은 공공데이터포털 yy1_bfr_prc = 작년 같은 날. "평년"이 아니다.
    vs_last_year_pct: float | None
    change_7d_pct: float | None
    # 지역을 골랐을 때만 채운다 (전국 평균과 비교해 "우리 동네가 싼지" 판단용)
    national_price: float | None = None
    region_vs_national_pct: float | None = None
    # 전국 평균이 공표되지 않아 조사 지역 평균으로 대체한 경우 구분
    price_source: str = "national"
    source_region_count: int | None = None


class BatchPricesResponse(BaseModel):
    region_code: str = ""
    count: int
    items: list[BatchPriceItem]
    # 요청했지만 품목을 찾지 못한 code (오탈자·단종 품목을 프런트가 정리할 수 있게)
    unknown_codes: list[str] = []
