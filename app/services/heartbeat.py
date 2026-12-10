"""외부 사망 감시(dead man's switch) — Healthchecks.io 핑.

우리 알림(alerts.notify)은 **우리 코드가 돌아야** 나간다. 컨테이너가 OOM으로
죽거나 앱이 기동에 실패하면 알릴 주체 자체가 없다. 2026-12-01 사고가 정확히
그 유형이었다 — 수집이 3일 멈췄는데 알림이 0건이었고 로그조차 없었다.

그래서 방향을 뒤집는다. 수집이 성공할 때마다 우리가 핑을 보내고, 핑이 끊기면
**바깥에서** 알려준다. 우리가 완전히 죽어도 작동하는 유일한 경로다.

핑 실패가 수집을 막아선 안 되므로 예외는 전부 삼킨다.
"""

import logging

import httpx

from app.config import settings

logger = logging.getLogger(__name__)

PING_TIMEOUT = 5.0


async def ping(suffix: str = "") -> bool:
    """Healthchecks에 핑. suffix: "" = 성공, "/fail" = 실패, "/start" = 시작.

    보냈으면 True. URL이 비어 있으면 아무 일도 안 한다.
    """
    base = settings.healthcheck_ping_url
    if not base:
        return False

    url = base.rstrip("/") + suffix
    try:
        async with httpx.AsyncClient(timeout=PING_TIMEOUT) as client:
            resp = await client.get(url)
            resp.raise_for_status()
        logger.info(f"[헬스핑{suffix or '/성공'}] 완료")
        return True
    except Exception as e:
        # 핑이 실패해도 수집은 계속돼야 한다. 다만 조용히 묻으면 감시가 죽은 걸
        # 모르게 되므로 로그는 남긴다.
        logger.warning(f"[헬스핑 실패{suffix}] ({type(e).__name__}) {e}")
        return False
