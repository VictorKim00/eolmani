"""
홈 렌더용 '오늘 가격' 짧은 TTL 캐시.

가격은 하루 두 번만 갱신되는데 홈 한 번 렌더에 DB 쿼리가 141회 들어간다
(프로덕션 응답 9.1초 측정). 검색 크롤러가 홈을 반복해 긁으면 그 비용이 그대로
반복되고, 동기 DB 호출이라 그 시간 내내 이벤트 루프가 막혀 APScheduler 트리거가
misfire로 폐기되는 데까지 이어졌다. 짧은 캐시 하나로 응답 속도와 수집 안정성을
같이 얻는다.

PriceItem은 렌더 경로에서 읽기만 하므로 캐시된 객체를 공유해도 안전하다.
"""

import logging
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from app.schemas.price import PricesTodayResponse
from app.services.collection_health import now_kst
from app.services.price_service import get_today_prices

logger = logging.getLogger(__name__)

# 수집이 하루 2회라 길게 잡아도 되지만, 수동 수집·백필 직후를 고려해 짧게 둔다.
# 수집 완료 시 invalidate()로 즉시 비우므로 실제로는 더 짧게 동작한다.
TTL = timedelta(seconds=60)

_cache: dict[str, tuple[datetime, PricesTodayResponse]] = {}


def get_today_prices_cached(db: Session, region_code: str = "") -> PricesTodayResponse:
    now = now_kst()
    hit = _cache.get(region_code)
    if hit is not None and now - hit[0] < TTL:
        return hit[1]

    data = get_today_prices(db, region_code=region_code)
    _cache[region_code] = (now, data)
    return data


def invalidate() -> None:
    """수집 직후 호출 — 새 가격이 최대 TTL만큼 늦게 보이는 것을 막는다."""
    if _cache:
        logger.info(f"[가격캐시] 무효화 ({len(_cache)}개 지역)")
    _cache.clear()
