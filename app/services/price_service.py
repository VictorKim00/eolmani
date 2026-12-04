from datetime import date, timedelta

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.models.item import Item
from app.models.price_history import PriceHistory
from app.schemas.price import PriceHistoryPoint, PriceHistoryResponse, PriceItem, PricesTodayResponse
from app.services.freshness import days_since, get_freshness, today_kst
from app.services.regions import REGION_LABEL


def _price_near(
    db: Session,
    item_id: int,
    target: date,
    region_code: str,
    window: int = 4,
) -> float | None:
    """
    target 날짜 직전 window일 이내 가장 최근 가격 반환.
    KAMIS가 dpr2(전일) 폴백으로 저장하거나 주말·휴일 공백이 생겨도 안전하게 조회.
    """
    row = db.execute(
        select(PriceHistory.price)
        .where(PriceHistory.item_id == item_id)
        .where(PriceHistory.source == "kamis")
        .where(PriceHistory.region_code == region_code)
        .where(PriceHistory.recorded_date <= target)
        .where(PriceHistory.recorded_date >= target - timedelta(days=window))
        .order_by(PriceHistory.recorded_date.desc())
        .limit(1)
    ).scalar_one_or_none()
    return float(row) if row else None


def _change_rate(current: float, past: float | None) -> float | None:
    if past is None or past == 0 or current == 0:
        return None
    return round((current - past) / past * 100, 2)


def _nearest_before(by_date: dict[date, float], target: date, days_back: int, window: int = 4) -> float | None:
    """target - days_back 시점 직전 window일 이내의 값. 주말·휴일 공백 대비."""
    wanted = target - timedelta(days=days_back)
    for back in range(window + 1):
        value = by_date.get(wanted - timedelta(days=back))
        if value is not None:
            return value
    return None


def _share_group_coupang_urls(items: list[PriceItem]) -> None:
    """같은 그룹 안에서 쿠팡 파트너스 링크를 공유한다.

    계절 품종을 추가할 때마다(배추(가을)·무(가을)) 파트너스 링크를 새로 만들지
    않으면 검색 URL 폴백이 나가 추적·수수료가 사라진다 — 홈 히어로에서 이미 한 번
    겪은 누수다(커밋 2ed6702). 쿠팡에서 파는 건 '배추'지 '월동배추'가 아니므로
    그룹 형제의 링크를 그대로 쓰는 게 맞다.
    """
    by_group: dict[str, str] = {}
    for item in items:
        if item.group_code and item.coupang_url and item.group_code not in by_group:
            by_group[item.group_code] = item.coupang_url
    for idx, item in enumerate(items):
        if item.coupang_url or not item.group_code:
            continue
        shared = by_group.get(item.group_code)
        if shared:
            items[idx] = item.model_copy(update={"coupang_url": shared})


def get_today_prices(db: Session, region_code: str = "") -> PricesTodayResponse:
    """
    품목별 가장 최근 가격을 반환한다.
    오늘 데이터가 없으면 어제 데이터로 자동 폴백.
    region_code='' 이 전국 평균, '1101'=서울 등.
    """
    subq = (
        select(
            PriceHistory.item_id,
            PriceHistory.price,
            PriceHistory.recorded_date,
        )
        .distinct(PriceHistory.item_id)  # PostgreSQL DISTINCT ON 전용
        .where(PriceHistory.source == "kamis")
        .where(PriceHistory.region_code == region_code)
        .order_by(PriceHistory.item_id, PriceHistory.recorded_date.desc())
        .subquery()
    )

    rows = db.execute(
        select(Item, subq.c.price, subq.c.recorded_date)
        .join(subq, Item.id == subq.c.item_id)
        .order_by(Item.category, Item.name)
    ).all()

    today = today_kst()

    # 지역 선택 시 전국 평균 가격을 한 번에 조회 (N+1 없이 vs_nation 계산)
    nation_price_by_item: dict[int, float] = {}
    if region_code != "":
        nation_subq = (
            select(PriceHistory.item_id, PriceHistory.price)
            .distinct(PriceHistory.item_id)
            .where(PriceHistory.source == "kamis")
            .where(PriceHistory.region_code == "")
            .order_by(PriceHistory.item_id, PriceHistory.recorded_date.desc())
            .subquery()
        )
        for item_id, p in db.execute(select(nation_subq.c.item_id, nation_subq.c.price)).all():
            nation_price_by_item[item_id] = float(p)

    items: list[PriceItem] = []

    for item, price, recorded_date in rows:
        price_float = float(price)
        past_7d  = _price_near(db, item.id, recorded_date - timedelta(days=7),  region_code)
        past_30d = _price_near(db, item.id, recorded_date - timedelta(days=30), region_code)

        vs_nation = None
        if region_code != "" and item.id in nation_price_by_item:
            np = nation_price_by_item[item.id]
            if np > 0:
                vs_nation = round((price_float - np) / np * 100, 1)

        items.append(PriceItem(
            item_id=item.id,
            code=item.code,
            name=item.name,
            category=item.category,
            unit=item.unit,
            price=price_float,
            recorded_date=recorded_date,
            change_7d=_change_rate(price_float, past_7d),
            change_30d=_change_rate(price_float, past_30d),
            change_avg=_change_rate(price_float, float(item.avg_year_price)) if item.avg_year_price else None,
            group_code=item.group_code,
            variant_label=item.variant_label,
            sort_order=item.sort_order,
            vs_nation=vs_nation,
            coupang_url=item.coupang_url,
            freshness=get_freshness(recorded_date, today),
            days_since=days_since(recorded_date, today),
            avg_year_price=float(item.avg_year_price) if item.avg_year_price else None,
        ))

    _share_group_coupang_urls(items)

    # 전국 평균이 공표되지 않는 품목은 조사 지역 평균으로 대체 (김·조기 등)
    if region_code == "":
        items = apply_regional_average_fallback(db, items, today)

    display_date = max((i.recorded_date for i in items), default=today)
    return PricesTodayResponse(date=display_date, region_code=region_code, count=len(items), items=items)


def get_item_history(db: Session, item_code: str, days: int = 30, region_code: str = "") -> PriceHistoryResponse | None:
    item = db.execute(select(Item).where(Item.code == item_code)).scalar_one_or_none()
    if item is None:
        return None

    coupang_url = item.coupang_url
    if not coupang_url and item.group_code:
        coupang_url = db.execute(
            select(Item.coupang_url)
            .where(Item.group_code == item.group_code)
            .where(Item.coupang_url.isnot(None))
            .where(Item.coupang_url != "")
            .order_by(Item.sort_order)
            .limit(1)
        ).scalar_one_or_none()

    def _fetch_points(since: date) -> list[PriceHistoryPoint]:
        rows = db.execute(
            select(PriceHistory.recorded_date, PriceHistory.price)
            .where(PriceHistory.item_id == item.id)
            .where(PriceHistory.source == "kamis")
            .where(PriceHistory.region_code == region_code)
            .where(PriceHistory.recorded_date >= since)
            .order_by(PriceHistory.recorded_date)
        ).all()
        return [PriceHistoryPoint(date=r.recorded_date, price=float(r.price)) for r in rows]

    points = _fetch_points(today_kst() - timedelta(days=days))

    # 쌀·곡물처럼 주간 업데이트 품목은 30일 창이 너무 좁음 → 1년으로 확장
    if len(points) < 7:
        points = _fetch_points(today_kst() - timedelta(days=365))

    # current_price: 전체 이력에서 해당 지역 최신값 사용
    latest_row = db.execute(
        select(PriceHistory.recorded_date, PriceHistory.price)
        .where(PriceHistory.item_id == item.id)
        .where(PriceHistory.source == "kamis")
        .where(PriceHistory.region_code == region_code)
        .order_by(PriceHistory.recorded_date.desc())
        .limit(1)
    ).one_or_none()

    current_price = float(latest_row.price) if latest_row else 0.0
    current_date  = latest_row.recorded_date if latest_row else today_kst()

    change_7d  = _change_rate(current_price, _price_near(db, item.id, current_date - timedelta(days=7),  region_code))
    change_30d = _change_rate(current_price, _price_near(db, item.id, current_date - timedelta(days=30), region_code))
    change_avg = _change_rate(current_price, float(item.avg_year_price)) if item.avg_year_price else None

    last_date = latest_row.recorded_date if latest_row else None
    price_source = "national"
    region_count = None

    # 전국 평균이 공표되지 않는 품목(김·조기 등)은 조사 지역 평균으로 대체한다.
    # 홈 카드와 같은 기준이어야 한다 — get_today_prices의 대체 로직과 짝이다.
    if region_code == "" and get_freshness(last_date) == "stale":
        series = regional_average_series(db, item.id, today_kst() - timedelta(days=days))
        if series and get_freshness(series[-1][0]) != "stale":
            points = [PriceHistoryPoint(date=d, price=p) for d, p, _ in series]
            last_date, current_price, region_count = series[-1]
            price_source = "regional_avg"
            by_date = {d: p for d, p, _ in series}
            change_7d = _change_rate(current_price, _nearest_before(by_date, last_date, 7))
            change_30d = _change_rate(current_price, _nearest_before(by_date, last_date, 30))
            change_avg = _change_rate(current_price, float(item.avg_year_price)) if item.avg_year_price else None

    return PriceHistoryResponse(
        item_code=item.code,
        item_name=item.name,
        unit=item.unit,
        category=item.category,
        current_price=current_price,
        avg_year_price=float(item.avg_year_price) if item.avg_year_price else None,
        change_7d=change_7d,
        change_30d=change_30d,
        change_avg=change_avg,
        points=points,
        coupang_url=coupang_url,
        last_date=last_date,
        freshness=get_freshness(last_date),
        days_since=days_since(last_date),
        price_source=price_source,
        source_region_count=region_count,
    )


def get_regional_snapshot(db: Session, item_code: str, max_age_days: int = 14) -> dict | None:
    """
    품목별 지역별 최신 가격 스냅샷 ("우리 동네 vs 전국" 비교표용).
    max_age_days 이내 데이터가 없는 지역은 결측으로 제외한다(오래된 값으로 착시 방지).
    """
    item = db.execute(select(Item).where(Item.code == item_code)).scalar_one_or_none()
    if item is None:
        return None

    cutoff = today_kst() - timedelta(days=max_age_days)
    subq = (
        select(
            PriceHistory.region_code,
            PriceHistory.price,
            PriceHistory.recorded_date,
        )
        .distinct(PriceHistory.region_code)
        .where(PriceHistory.item_id == item.id)
        .where(PriceHistory.source == "kamis")
        .where(PriceHistory.recorded_date >= cutoff)
        .order_by(PriceHistory.region_code, PriceHistory.recorded_date.desc())
        .subquery()
    )
    rows = db.execute(
        select(subq.c.region_code, subq.c.price, subq.c.recorded_date)
    ).all()

    national_price: float | None = None
    cities: list[dict] = []
    for region_code, price, recorded_date in rows:
        price_float = float(price)
        if region_code == "":
            national_price = price_float
            continue
        cities.append({
            "code": region_code,
            "label": REGION_LABEL.get(region_code, region_code),
            "price": price_float,
            "recorded_date": recorded_date,
        })

    if not cities:
        return None

    cities.sort(key=lambda c: c["price"])
    for c in cities:
        c["vs_nation"] = (
            round((c["price"] - national_price) / national_price * 100, 1)
            if national_price else None
        )

    cheapest = cities[0]
    priciest = cities[-1]
    spread_pct = (
        round((priciest["price"] - cheapest["price"]) / cheapest["price"] * 100, 1)
        if cheapest["price"] else None
    )

    return {
        "national_price": national_price,
        "cities": cities,
        "cheapest": cheapest,
        "priciest": priciest,
        "spread_pct": spread_pct,
    }


def get_event_summary(db: Session, items: list[PriceItem], item_codes_ordered: list[str]) -> dict | None:
    """
    홈 화면에 이미 조회된 오늘의 가격 목록(items)에서 item_codes_ordered에 해당하는 품목만
    골라 합산 총액 + 작년 이맘때 대비 %를 계산한다 (추석 성수품 등 이벤트 배너용).

    - 합산 총액: 골라낸 전체 품목 기준(품목당 1단위)
    - 작년 대비 %: avg_year_price(공공데이터포털 yy1_bfr_prc, "1년 전 같은 날짜" 값)가
      있는 품목만으로 계산 — 없는 품목은 총액엔 포함하되 비교에서는 제외하고 몇 개가
      반영됐는지 별도로 알려준다(착시 방지).
    """
    by_code = {i.code: i for i in items}
    picked = [by_code[c] for c in item_codes_ordered if c in by_code]
    if not picked:
        return None

    ids = [i.item_id for i in picked]
    rows = db.execute(select(Item.id, Item.avg_year_price).where(Item.id.in_(ids))).all()
    avg_year_by_id = {r.id: float(r.avg_year_price) for r in rows if r.avg_year_price}

    total_current = sum(i.price for i in picked)
    yoy_covered = [i for i in picked if i.item_id in avg_year_by_id]
    total_last_year_covered = sum(avg_year_by_id[i.item_id] for i in yoy_covered)
    total_current_covered = sum(i.price for i in yoy_covered)

    yoy_pct = (
        round((total_current_covered - total_last_year_covered) / total_last_year_covered * 100, 1)
        if total_last_year_covered > 0 else None
    )

    return {
        # 주의: 딕셔너리 키 "items"는 쓰지 말 것 — Jinja가 dict.items() 메서드로 오인해
        # 템플릿에서 event_summary.items 가 리스트가 아니라 바운드 메서드로 잡힌다.
        "cards": picked,
        "total_current": total_current,
        "total_count": len(picked),
        "yoy_pct": yoy_pct,
        "yoy_covered_count": len(yoy_covered),
    }


# ── 전국 평균 대체 ────────────────────────────────────────────────
# 김·조기처럼 기간별 API에 전국 코드(sgg_cd=1000)가 없는 품목은 전국 평균이
# 공표되지 않는다. 지역 가격은 매일 들어오는데 기본 화면(전국 평균)에서는
# 몇 달 전 값이 "오래된 가격"으로 떠 있었다. 조사 지역 평균으로 대신 보여주되,
# 공식 전국 평균과 섞이지 않도록 price_source로 구분한다.

# 이보다 적은 지역이 조사된 날은 평균이라 부르기 어렵다
MIN_REGIONS_FOR_AVERAGE = 5
# 이 기간 안에 지역 조사가 있어야 대체한다
REGIONAL_LOOKBACK_DAYS = 7

_REGIONAL_AVG_SQL = text("""
    WITH recent AS (
        SELECT item_id, recorded_date, price
        FROM price_history
        WHERE source = 'kamis' AND region_code <> '' AND recorded_date >= :since
    ),
    latest AS (
        SELECT item_id, max(recorded_date) AS d FROM recent GROUP BY item_id
    )
    SELECT r.item_id, l.d AS recorded_date, avg(r.price) AS price, count(*) AS regions
    FROM recent r
    JOIN latest l ON l.item_id = r.item_id AND r.recorded_date = l.d
    GROUP BY r.item_id, l.d
    HAVING count(*) >= :min_regions
""")


def apply_regional_average_fallback(
    db: Session, items: list[PriceItem], today: date | None = None
) -> list[PriceItem]:
    """전국 평균이 지역 조사보다 오래된 품목을 지역 평균으로 대체한다.

    전국 평균 목록(region_code='')에만 쓴다. 지역을 고른 사용자는 그 지역의
    실제 가격을 봐야 하므로 대체하지 않는다.
    """
    if not items:
        return items

    today = today or today_kst()
    rows = db.execute(
        _REGIONAL_AVG_SQL,
        {
            "since": today - timedelta(days=REGIONAL_LOOKBACK_DAYS),
            "min_regions": MIN_REGIONS_FOR_AVERAGE,
        },
    ).all()
    by_item = {r.item_id: r for r in rows}

    for idx, item in enumerate(items):
        # **전국 평균이 아예 끊긴 품목만** 대체한다.
        # 공표 지연으로 전국 평균이 2~3일 늦는 건 정상이고, 그것까지 지역 평균으로
        # 갈아끼우면 거의 모든 품목이 대체돼(실측 50/66) 공식 수치가 사라진다.
        if item.freshness != "stale":
            continue
        row = by_item.get(item.item_id)
        if row is None:
            continue
        if get_freshness(row.recorded_date, today) == "stale":
            continue  # 지역도 오래됐으면 대체할 이유가 없다

        price = float(row.price)
        items[idx] = item.model_copy(update={
            "price": price,
            "recorded_date": row.recorded_date,
            "freshness": get_freshness(row.recorded_date, today),
            "days_since": days_since(row.recorded_date, today),
            "price_source": "regional_avg",
            "source_region_count": row.regions,
            # 지역 평균 시계열을 따로 만들지 않으므로 기간 변동률은 비운다.
            # 전국 평균 이력과 섞어서 계산하면 품종 교체처럼 가짜 변동이 생긴다.
            "change_7d": None,
            "change_30d": None,
            "change_avg": _change_rate(price, item.avg_year_price),
        })
    return items


def regional_average_series(
    db: Session, item_id: int, since: date, min_regions: int = MIN_REGIONS_FOR_AVERAGE
) -> list[tuple[date, float, int]]:
    """날짜별 조사 지역 평균 시계열. (날짜, 평균가, 지역 수)

    전국 평균이 공표되지 않는 품목의 상세 페이지용. 홈 카드만 대체하고 상세는
    옛 전국 평균을 그대로 두면, 같은 품목이 홈에서는 최신·상세에서는 오래된
    가격으로 보여 더 혼란스럽다.
    """
    rows = db.execute(
        text("""
            SELECT recorded_date, avg(price) AS price, count(*) AS regions
            FROM price_history
            WHERE item_id = :item_id AND source = 'kamis' AND region_code <> ''
              AND recorded_date >= :since
            GROUP BY recorded_date
            HAVING count(*) >= :min_regions
            ORDER BY recorded_date
        """),
        {"item_id": item_id, "since": since, "min_regions": min_regions},
    ).all()
    return [(r.recorded_date, float(r.price), r.regions) for r in rows]
