import logging
from collections import defaultdict
from contextlib import asynccontextmanager
from datetime import timedelta
from urllib.parse import quote_plus

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.concurrency import run_in_threadpool
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.api.prices import router as prices_router
from app.config import settings
from app.database import get_db
from app.models.item import Item as ItemModel
from app.scheduler.price_collector import collect_if_stalled, collect_prices, start_scheduler, stop_scheduler
from app.services.alerts import notify
from app.services.collection_health import get_data_health
from app.services.self_heal import maybe_self_heal
from app.services.events_service import get_active_event, get_event
from app.services.freshness import FRESHNESS_LABEL, today_kst
from app.services.home_picks import (
    fresh_ratio,
    pick_deals,
    pick_hero,
    pick_wait,
    signal_counts,
    split_off_season,
    split_season_picks,
    survey_basis,
)
from app.services.price_cache import get_today_prices_cached
from app.services.price_service import get_event_summary, get_item_history, get_regional_snapshot
from app.services.price_stats_service import enrich_season_picks, get_month_vs_annual
from app.services.regions import (
    REGION_COORDS,
    REGION_GROUPS,
    REGION_LABEL,
    REGION_SLUG,
    REGION_WEATHER_LABEL,
    REGIONS,
    SEO_REGIONS,
    SLUG_TO_REGION,
    normalize_region,
)
from app.services.season_service import get_this_month_season
from app.services.staples import STAPLE_ITEMS
from app.services.signal_service import SIGNAL_EMOJI, SIGNAL_LABEL, compute_signal, get_action
from app.services.weather_client import WEEKDAY_KO, fetch_forecast
from app.services.weather_impact_service import get_impacts, get_week_summary

# None = freshness stale로 판단 보류 → 카테고리 안에서 맨 뒤로 보낸다
# 앱 로거 설정. uvicorn은 자기 로거만 구성하므로 app.* 로거는 핸들러 없는 root로
# 전파돼 Python lastResort(WARNING)로 떨어진다. 그래서 "[수집 시작]" 같은 INFO
# 로그가 한 줄도 안 남았고, 수집이 멈춘 걸 아무도 알 수 없었다.
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
# httpx의 INFO 로그는 요청 URL 전체를 찍는다 — data.go.kr 호출은 serviceKey를
# 쿼리스트링에 담으므로 그대로 두면 API 키가 로그에 쌓인다. WARNING으로 낮춘다.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

_SIG_ORDER: dict[str | None, int] = {"green": 0, "yellow": 1, "red": 2, None: 3}

# 지역 페이지를 sitemap에 넣을 때 요구하는 최신성. 오래된 조합은 넣지 않는다.
SITEMAP_REGION_MAX_AGE_DAYS = 14

CATEGORY_EMOJI: dict[str, str] = {
    "곡물": "🌾",
    "채소": "🥬",
    "과일": "🍎",
    "축산": "🥩",
    "수산": "🐟",
}

# 묶음 단위 → (나누는 수, 표시 단위) — 1개·1구·1kg당 환산
UNIT_DIVISOR: dict[str, tuple[int, str]] = {
    "10개": (10, "1개당"),
    "30구": (30, "1구당"),
    "20kg": (20, "1kg당"),
    "500g": (5, "100g당"),
}

# 그룹 카드에서 보여줄 표시 이름
GROUP_DISPLAY_NAMES: dict[str, str] = {
    "beef_korean": "소고기(한우)",
    "pork": "돼지고기",
    "rice": "쌀",
    "cucumber": "오이",
    "pumpkin": "호박",
    "lettuce": "상추",
    "grape": "포도",
    "apple": "사과",
    "cabbage": "배추",
    "radish": "무",
}


def _group_default(variants: list):
    """그룹 카드 대표로 쓸 변형 선택.

    배추·무처럼 계절마다 조사 품종이 바뀌는 그룹은 sort_order 1순위가 비시즌이라
    몇 달째 멈춘 가격이 대표로 뜬다(월동배추는 5월이 마지막 조사였다).
    조사가 가장 최근인 변형을 대표로 삼고, 전부 오래됐으면 원래 순서를 따른다.
    """
    judgeable = [v for v in variants if v.freshness != "stale"]
    pool = judgeable or variants
    return max(pool, key=lambda v: v.recorded_date)


def _build_category_cards(items_in_cat: list) -> list:
    """
    카테고리 내 품목을 group_code 기준으로 묶어 카드 목록을 반환.
    그룹 품목은 첫 등장 위치에 ONE 그룹 카드로 삽입.
    반환 요소 형태:
      {"is_group": False, "item": PriceItem}
      {"is_group": True, "group_code": str, "group_name": str,
       "default": PriceItem, "variants": [PriceItem, ...]}
    """
    group_map: dict[str, list] = {}
    for item in items_in_cat:
        if item.group_code:
            group_map.setdefault(item.group_code, []).append(item)

    for code in group_map:
        group_map[code].sort(key=lambda x: x.sort_order)

    cards: list = []
    seen_groups: set = set()

    for item in items_in_cat:
        if item.group_code:
            if item.group_code not in seen_groups:
                variants = group_map[item.group_code]
                cards.append({
                    "is_group": True,
                    "group_code": item.group_code,
                    "group_name": GROUP_DISPLAY_NAMES.get(item.group_code, item.name),
                    "default": _group_default(variants),
                    "variants": variants,
                })
                seen_groups.add(item.group_code)
        else:
            cards.append({"is_group": False, "item": item})

    return cards


@asynccontextmanager
async def lifespan(app: FastAPI):
    start_scheduler()

    # 배포·재시작으로 06:00 / 15:00 job을 놓쳤을 때 메운다.
    # 전에는 price_history의 최신 날짜로 판단했는데, 공공데이터 공표가 늦으면
    # 수집이 정상이어도 날짜가 안 늘어나 매 재시작마다 2~3분짜리 전체 수집이
    # 돌았다. 이제 "마지막 성공 수집 시각"으로 판단한다.
    import asyncio
    # 참조를 들고 있지 않으면 실행 도중 GC 대상이 될 수 있다
    app.state.startup_task = asyncio.create_task(collect_if_stalled("startup"))

    yield
    stop_scheduler()


app = FastAPI(title="얼마니", version="0.1.0", lifespan=lifespan)
app.include_router(prices_router)
app.mount("/static", StaticFiles(directory="app/static"), name="static")


_NON_CANONICAL_HOSTS = {"railway.app", "eolmani.com"}  # www 없는 루트 도메인 + railway 서브도메인


@app.middleware("http")
async def self_heal_on_traffic(request: Request, call_next):
    """요청 트래픽을 수집 정체 점검 계기로 쓴다 (app/services/self_heal.py 참고).
    대부분의 요청은 타임스탬프 비교 한 번으로 끝나고, 실제 점검은 백그라운드."""
    await maybe_self_heal()
    return await call_next(request)


@app.middleware("http")
async def redirect_to_canonical(request: Request, call_next):
    """비정규 호스트(railway.app, eolmani.com)를 https://www.eolmani.com으로 301 리다이렉트.
    Google이 http://eolmani.com/ 을 canonical로 선택하는 문제를 방지한다."""
    host = request.headers.get("host", "").split(":")[0]  # 포트 제거
    if any(h in host for h in _NON_CANONICAL_HOSTS) and host != "www.eolmani.com":
        path = request.url.path
        qs = f"?{request.url.query}" if request.url.query else ""
        return RedirectResponse(url=f"https://www.eolmani.com{path}{qs}", status_code=301)
    return await call_next(request)

templates = Jinja2Templates(directory="app/templates")
templates.env.filters["urlencode_str"] = quote_plus


@app.head("/")
async def index_head() -> Response:
    """일부 크롤러·업타임 모니터가 HEAD로 홈을 확인한다.
    FastAPI는 (Starlette 기본 Route와 달리) GET 라우트에 HEAD를 자동으로 열어주지 않아
    별도 등록이 필요 — 전체 조회 로직을 다 태우지 않도록 가벼운 200만 반환한다."""
    return Response(status_code=200)


@app.get("/")
async def index(request: Request, region: str = "", event: str = "", db: Session = Depends(get_db)):
    region_code = normalize_region(region)
    # 동기 SQLAlchemy 호출이라 그대로 await 없이 부르면 이벤트 루프가 막힌다
    # (홈 1회 = 쿼리 141회·프로덕션 9.1초 → APScheduler 트리거 misfire의 원인).
    # threadpool로 밀어내고, 캐시로 반복 비용을 없앤다.
    data = await run_in_threadpool(get_today_prices_cached, db, region_code)

    # 명절·시즌 이벤트 프리셋 (예: ?event=chuseok).
    # ?event= 명시 시 기간 무관하게 노출(공유 링크가 기간 끝나도 안 깨지게), 없으면
    # 기간 안일 때만 자동 노출(공유 안 해도 방문자가 그냥 보게 하기 위함).
    if event:
        active_slug, event_def = event, get_event(event)
    else:
        auto = get_active_event()
        active_slug, event_def = auto if auto else ("", None)
    event_summary = get_event_summary(db, data.items, event_def["item_codes"]) if event_def else None

    # 신호등 계산 (정렬에 먼저 사용)
    signals = {
        i.code: compute_signal(i.change_avg, i.change_30d, i.change_7d, i.freshness)
        for i in data.items
    }

    today_date = today_kst()

    # 철 지난 품목(stale + 비시즌)은 메인 목록에서 빼 하단 접기로 보낸다.
    # 집계(요약 타일·excluded_count)는 전체 품목 기준을 유지한다 — 숨긴 품목이
    # 계산에서도 사라지면 "오래된 가격 N개 제외"가 실제보다 작아진다.
    listed_items, off_season_items = split_off_season(data.items, today_date.month)
    off_season_items.sort(key=lambda i: i.name)

    # 카테고리별 그룹핑 — 카테고리 내부는 🟢→🟡→🔴 신호 우선 정렬
    raw_categories: dict[str, list] = defaultdict(list)
    for item in sorted(listed_items, key=lambda i: _SIG_ORDER.get(signals.get(i.code), 1)):
        raw_categories[item.category].append(item)

    category_cards: dict[str, list] = {
        cat: _build_category_cards(items)
        for cat, items in raw_categories.items()
    }

    # TOP 5 오늘의 특가: 7일 대비 하락폭이 큰 순 (그룹 default 포함)
    all_for_deals = [
        (c["default"] if c["is_group"] else c["item"])
        for cards in category_cards.values()
        for c in cards
    ]
    deals = pick_deals(all_for_deals)

    # 신호등 분포 (요약 배너용) — stale 품목은 세지 않고 excluded로 분리
    counts = signal_counts(data.items, signals)
    green_count = counts["green"]
    yellow_count = counts["yellow"]
    red_count = counts["red"]
    top_deal = deals[0] if deals else None

    # 이번 주 일~토 구조 — 과거 날짜도 실제 날씨 데이터 포함
    days_since_sunday = (today_date.weekday() + 1) % 7  # 일=0, 월=1, ..., 토=6
    week_start = today_date - timedelta(days=days_since_sunday)

    region_lat, region_lon = REGION_COORDS[region_code]
    forecast_full = await fetch_forecast(region_lat, region_lon, days=7, past_days=days_since_sunday)
    forecast_future = [d for d in forecast_full if d["date"] >= today_date.strftime("%Y-%m-%d")]
    impacts = get_impacts(forecast_future)
    week_summary = get_week_summary(forecast_future)

    forecast_lookup = {d["date"]: d for d in forecast_full}
    week_days = []
    for i in range(7):
        d = week_start + timedelta(days=i)
        d_str = d.strftime("%Y-%m-%d")
        if d_str in forecast_lookup:
            entry = {**forecast_lookup[d_str], "is_today": d == today_date, "is_past": d < today_date}
        else:
            entry = {
                "date": d_str,
                "weekday": WEEKDAY_KO[d.weekday()],
                "is_past": True,
                "is_today": False,
                "temp_max": None,
                "temp_min": None,
                "precip_prob": 0,
                "emoji": None,
            }
        week_days.append(entry)

    # 시즌 캘린더 — item_code 없는 미추적 품목 제외, 나머지에 신호등·가격·월별 통계 주입
    season = get_this_month_season()
    season["picks"] = [p for p in season["picks"] if p.get("item_code")]
    season["picks"] = await run_in_threadpool(
        enrich_season_picks, db, season["picks"], today_date.month
    )
    item_map = {i.code: i for i in data.items}
    for pick in season["picks"]:
        code = pick.get("item_code")
        if code and code in item_map:
            item = item_map[code]
            pick["signal"] = signals[code]
            pick["price"] = item.price
            pick["unit"] = item.unit
        else:
            # 신호만 지우고 price를 남기면 이전 렌더 값이 그대로 보인다
            pick["signal"] = None
            pick["price"] = None
            pick["unit"] = None

    # 🔴 품목은 "지금 사두면 이득"에서 빼고 "제철이지만 비싸요"로 옮긴다
    season["picks"], season["expensive"] = split_season_picks(
        season["picks"], data.items, signals
    )

    category_counts = {cat: len(cards) for cat, cards in category_cards.items()}

    # 히어로 카드: 🟢 품목 중 평년 대비 가장 저렴한 순 최대 3개
    hero_items = pick_hero(data.items, signals)

    # 거울상: 🔴 중 작년 대비 가장 비싼 순. '제철이지만 비싸요'와 겹치지 않게
    # 그 섹션이 이미 세운 품목은 뺀다.
    wait_items = pick_wait(
        data.items,
        signals,
        exclude={p["item_code"] for p in season["expensive"] if p.get("item_code")},
    )

    # 데이터 기준일 라벨 — 최빈 조사일을 그대로 말한다.
    # 전에는 fresh(0~3일) 비율이 80% 미만이면 "일부 품목 조사 지연"을 띄웠는데,
    # 전국 평균이 축산만 매일·나머지는 주 단위로 공표돼 그 경고가 상시로 켜져 있었다.
    # max()가 아니라 최빈값인 이유는 survey_basis 주석 참고.
    ratio = fresh_ratio([i for i in data.items if i.freshness != "stale"])
    data_date_label, data_date_warn = survey_basis(data.items, today_date)

    return templates.TemplateResponse(
        request,
        "index.html",
        {
            "today": today_date.strftime("%Y년 %m월 %d일"),
            "data_date_label": data_date_label,
            "data_date_warn": data_date_warn,
            "category_cards": category_cards,
            "category_counts": category_counts,
            "off_season_items": off_season_items,
            "estimate_count": sum(1 for i in data.items if i.price_source == "chain_estimate"),
            # 장바구니가 비었을 때 보여줄 원클릭 칩. 자주 사는 품목 중 지금 데이터가 있는 것만.
            "staple_chips": [
                {"code": i.code, "name": i.name}
                for i in data.items
                if i.code in STAPLE_ITEMS and i.freshness != "stale"
            ][:5],
            "category_emoji": CATEGORY_EMOJI,
            "unit_divisor": UNIT_DIVISOR,
            "total_count": data.count,
            "deals": deals,
            "signals": signals,
            "signal_emoji": SIGNAL_EMOJI,
            "signal_label": SIGNAL_LABEL,
            "green_count": green_count,
            "yellow_count": yellow_count,
            "red_count": red_count,
            "judgeable_count": counts["judgeable"],
            "excluded_count": counts["excluded"],
            "fresh_ratio": ratio,
            "freshness_label": FRESHNESS_LABEL,
            "top_deal": top_deal,
            "season": season,
            "week_days": week_days,
            "impacts": impacts,
            "week_summary": week_summary,
            "hero_items": hero_items,
            "wait_items": wait_items,
            "event_def": event_def,
            "event_summary": event_summary,
            "current_event": active_slug if event_def else "",
            "regions": REGIONS,
            "region_groups": REGION_GROUPS,
            "current_region_code": region_code,
            "current_region_label": REGION_LABEL[region_code],
            # 상세 페이지 링크에 붙일 쿼리스트링 — 지역을 고른 사용자가 카드를
            # 누르면 전국 평균 페이지로 떨어지던 문제를 막는다
            "region_qs": f"?region={region_code}" if region_code else "",
            "weather_location_label": REGION_WEATHER_LABEL[region_code],
            "ga_id": settings.google_analytics_id,
            "google_site_verification": settings.google_site_verification,
            "naver_site_verification": settings.naver_site_verification,
        },
    )


# 동기 DB 호출만 하므로 일부러 async def가 아니다 — FastAPI가 threadpool에서
# 실행해 이벤트 루프를 막지 않는다.
@app.get("/items/{item_code}/{region_slug}")
def item_region_detail(
    item_code: str, region_slug: str, request: Request, db: Session = Depends(get_db)
):
    """지역별 품목 페이지 — "서울 사과 가격" 같은 롱테일 검색용.

    `/items/{code}?region=1101`은 canonical이 쿼리를 빼기 때문에 색인되지 않는다
    (중복 방지). 검색에 걸리려면 고유 URL이 필요해서 경로로 분리했다.

    **얇은 페이지 양산은 역효과다.** 그래서 두 가지를 지킨다.
      - 그 지역에 그 품목 데이터가 아예 없으면 404
      - 색인은 SEO_REGIONS에 있는 지역만. 나머지는 열리되 noindex
    """
    region_code = SLUG_TO_REGION.get(region_slug)
    if region_code is None:
        raise HTTPException(status_code=404, detail="지역을 찾을 수 없습니다")

    history = get_item_history(db, item_code, days=180, region_code=region_code)
    if history is None or not history.points:
        raise HTTPException(status_code=404, detail="이 지역의 가격 데이터가 없습니다")

    signal = compute_signal(
        history.change_avg, history.change_30d, history.change_7d, history.freshness
    )
    snapshot = get_regional_snapshot(db, item_code)
    region_label = REGION_LABEL.get(region_code, region_code)

    # 이 지역이 전국에서 몇 번째로 싼가 — 이 페이지에만 있는 정보다.
    # 지역마다 같은 내용을 찍어내면 구글이 중복으로 본다.
    rank = total = None
    vs_national = None
    cheaper: list[dict] = []
    if snapshot and snapshot.get("national_price"):
        nat = float(snapshot["national_price"])
        if nat > 0:
            vs_national = (history.current_price - nat) / nat * 100
    if snapshot and snapshot.get("cities"):
        cities = snapshot["cities"]           # 가격 오름차순
        total = len(cities)
        for i, c in enumerate(cities, 1):
            if c["code"] == region_code:
                rank = i
                cheaper = cities[: i - 1][-3:]
                break

    return templates.TemplateResponse(
        request,
        "item_region.html",
        {
            "history": history,
            "signal": signal,
            "signal_emoji": SIGNAL_EMOJI,
            "signal_label": SIGNAL_LABEL,
            "region_code": region_code,
            "region_slug": region_slug,
            "region_slug_map": REGION_SLUG,
            "region_locked": True,
            "region_groups": REGION_GROUPS,
            "current_region_code": region_code,
            "regions": REGIONS,
            "region_label": region_label,
            "regional_snapshot": snapshot,
            "rank": rank,
            "vs_national": vs_national,
            "total_cities": total,
            "cheaper_cities": cheaper,
            "chart_labels": [str(p.date) for p in history.points],
            "chart_prices": [p.price for p in history.points],
            "indexable": region_code in SEO_REGIONS,
            "today": today_kst().strftime("%Y년 %m월 %d일"),
            "google_site_verification": settings.google_site_verification,
            "naver_site_verification": settings.naver_site_verification,
            "google_analytics_id": settings.google_analytics_id,
        },
    )


@app.get("/items/{item_code}")
def item_detail(item_code: str, request: Request, region: str = "", db: Session = Depends(get_db)):
    region_code = normalize_region(region)
    history = get_item_history(db, item_code, days=180, region_code=region_code)
    if history is None:
        raise HTTPException(status_code=404, detail="품목을 찾을 수 없습니다")

    signal = compute_signal(history.change_avg, history.change_30d, history.change_7d, history.freshness)

    today_date = today_kst()
    chart_labels = [str(p.date) for p in history.points]
    chart_prices = [p.price for p in history.points]
    month_stats = get_month_vs_annual(db, item_code, today_date.month)
    action = get_action(signal, history.change_7d, history.change_30d, month_stats, history.freshness)
    regional_snapshot = get_regional_snapshot(db, item_code)

    # 같은 그룹의 형제 품목 조회 (탭 전환용)
    current_item = db.execute(
        select(ItemModel).where(ItemModel.code == item_code)
    ).scalar_one_or_none()
    siblings: list[ItemModel] = []
    if current_item and current_item.group_code:
        siblings = db.execute(
            select(ItemModel)
            .where(ItemModel.group_code == current_item.group_code)
            .order_by(ItemModel.sort_order)
        ).scalars().all()

    # 데이터 기준일 라벨
    if history.points:
        last_point_date = history.points[-1].date
        if last_point_date == today_date:
            data_date_label = None
        elif last_point_date == today_date - timedelta(days=1):
            data_date_label = "어제 기준"
        else:
            data_date_label = f"{last_point_date.strftime('%-m/%-d')} 기준"
    else:
        data_date_label = None

    return templates.TemplateResponse(
        request,
        "item_detail.html",
        {
            "today": today_date.strftime("%Y년 %m월 %d일"),
            "data_date_label": data_date_label,
            "history": history,
            "signal": signal,
            "signal_emoji": SIGNAL_EMOJI,
            "signal_label": SIGNAL_LABEL,
            "freshness_label": FRESHNESS_LABEL,
            "unit_divisor": UNIT_DIVISOR,
            "chart_labels": chart_labels,
            "chart_prices": chart_prices,
            "month_stats": month_stats,
            "current_month": today_date.month,
            "action": action,
            "regional_snapshot": regional_snapshot,
            "siblings": siblings,
            "current_item_code": item_code,
            "group_display_name": GROUP_DISPLAY_NAMES.get(
                current_item.group_code if current_item else "", ""
            ),
            "regions": REGIONS,
            "region_groups": REGION_GROUPS,
            "current_region_code": region_code,
            "current_region_label": REGION_LABEL[region_code],
            "region_qs": f"?region={region_code}" if region_code else "",
            "ga_id": settings.google_analytics_id,
            "google_site_verification": settings.google_site_verification,
            "naver_site_verification": settings.naver_site_verification,
        },
    )


@app.get("/robots.txt", response_class=PlainTextResponse)
def robots_txt():
    return "User-agent: *\nAllow: /\nSitemap: https://www.eolmani.com/sitemap.xml\n"


@app.get("/sitemap.xml", response_class=PlainTextResponse)
def sitemap_xml(db: Session = Depends(get_db)):
    """품목 페이지 + 지역별 품목 페이지.

    지역 페이지는 **데이터가 실제로 있는 조합만** 넣는다. 빈 페이지를 대량으로
    올리면 색인 품질이 떨어져 전체가 손해다. 색인 대상 지역(SEO_REGIONS)도
    단계적으로 넓힌다 — 한 번에 수백 개를 내면 "얇은 페이지 양산"으로 보인다.
    """
    items = db.execute(select(ItemModel.code)).scalars().all()
    base = "https://www.eolmani.com"
    urls = [f"<url><loc>{base}/</loc><changefreq>daily</changefreq><priority>1.0</priority></url>"]
    for code in items:
        urls.append(f"<url><loc>{base}/items/{code}</loc><changefreq>daily</changefreq><priority>0.8</priority></url>")

    # (품목, 지역) 중 최근 조사 데이터가 있는 조합
    cutoff = today_kst() - timedelta(days=SITEMAP_REGION_MAX_AGE_DAYS)
    pairs = db.execute(
        text("""
            SELECT DISTINCT i.code, p.region_code
              FROM price_history p
              JOIN items i ON i.id = p.item_id
             WHERE p.region_code = ANY(:regions)
               AND p.recorded_date >= :cutoff
        """),
        {"regions": SEO_REGIONS, "cutoff": cutoff},
    ).all()
    for code, region_code in pairs:
        slug = REGION_SLUG.get(region_code)
        if not slug:
            continue
        urls.append(
            f"<url><loc>{base}/items/{code}/{slug}</loc>"
            f"<changefreq>daily</changefreq><priority>0.6</priority></url>"
        )

    body = "\n".join(urls)
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
{body}
</urlset>"""


@app.get("/health")
def health():
    return {"status": "ok"}


def _require_admin(request: Request) -> None:
    """관리자 인증. ADMIN_SECRET 미설정 시에도 차단(fail-closed)."""
    secret = settings.admin_secret
    if not secret or request.headers.get("X-Admin-Key", "") != secret:
        raise HTTPException(status_code=401, detail="Unauthorized")


@app.post("/admin/collect")
async def admin_collect(request: Request, background: BackgroundTasks):
    """수동 가격 수집 트리거 (배포 직후 데이터 갱신용). **백그라운드로 돈다.**

    전에는 수집이 끝날 때까지 기다렸다가 응답했는데, 깊은 스윕(월요일·수동 수집)은
    5분 넘게 걸려서 Railway 프록시가 먼저 끊었다 — 호출자는 502/upstream error를
    받는데 서버에서는 계속 돌고 있어, 성공인지 실패인지 알 수 없었다.

    이제 즉시 응답하고 수집은 뒤에서 돈다. 진행 상황은 /health/data의
    last_success_at으로 확인한다. 중복 호출은 collect_prices의 asyncio.Lock이 막는다.
    """
    _require_admin(request)
    background.add_task(collect_prices, trigger="admin")
    return {
        "status": "accepted",
        "message": "수집을 시작했습니다. 진행 상황은 /health/data의 last_success_at으로 확인하세요.",
    }


@app.post("/admin/test-alert")
async def admin_test_alert(request: Request):
    """알림 채널이 실제로 동작하는지 확인. 쿨다운을 무시하고 한 통 보낸다.

    이게 없으면 알림이 가는지 보려면 진짜 장애가 나기를 기다려야 한다.
    채널(Discord/Slack/Telegram)을 바꿀 때마다 재사용한다.
    """
    _require_admin(request)
    sent = await notify(
        "\u2705 얼마니 알림 테스트입니다.\n"
        "이 메시지가 보이면 장애·데이터 이상 알림이 정상 동작합니다.",
        key="test",
        force=True,
    )
    if not sent:
        return {
            "status": "not_sent",
            "message": "ALERT_WEBHOOK_URL이 비어 있거나 전송에 실패했습니다. 서버 로그를 확인하세요.",
        }
    return {"status": "ok", "message": "알림을 보냈습니다. 메신저를 확인하세요."}


@app.post("/admin/backfill")
async def admin_backfill(request: Request):
    """누락 날짜 백필 트리거. Body: {"date_from": "YYYY-MM-DD", "date_to": "YYYY-MM-DD"}"""
    _require_admin(request)
    body = await request.json()
    from datetime import date as _date
    from app.scheduler.price_collector import backfill_prices
    date_from = _date.fromisoformat(body["date_from"])
    date_to = _date.fromisoformat(body["date_to"])
    await backfill_prices(date_from, date_to)
    return {"status": "ok", "message": f"백필 완료: {date_from} ~ {date_to}"}


@app.get("/health/data")
def health_data(db: Session = Depends(get_db)):
    """수집 파이프라인 헬스. 마지막 성공 수집이 36시간을 넘으면 503.

    외부 모니터(UptimeRobot 등)가 이 경로를 보면 수집 중단을 즉시 알 수 있다.
    데이터 최신일이 아니라 '성공 수집 시각' 기준이라, 공표 지연으로 인한
    거짓 경보가 나지 않는다."""
    health = get_data_health(db)
    if health["status"] != "ok":
        return JSONResponse(health, status_code=503)
    return health


@app.get("/health/db")
def health_db(db: Session = Depends(get_db)):
    db.execute(text("SELECT 1"))
    return {"status": "ok", "db": "connected"}
