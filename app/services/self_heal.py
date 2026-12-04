"""
들어오는 요청을 계기로 수집 정체를 복구하는 자가 치유 장치.

왜 필요한가: APScheduler는 같은 프로세스 안에서 돈다. 트리거가 폐기되거나
(misfire) 스케줄러 자체가 죽으면 다음 배포까지 아무도 수집하지 않는다.
실제로 2026-12-01 이후 사흘간 그 상태였다.

얼마니는 검색 크롤러 트래픽이 상시로 들어오므로, 그 요청을 점검 계기로 쓰면
외부 cron이나 모니터를 붙이지 않고도 하루 여러 번 복구 기회가 생긴다.

비용: 거의 모든 요청은 모듈 변수 타임스탬프 비교 한 번으로 끝난다(DB 접근 없음).
10분에 한 번만 실제 점검을 하고, 그 점검도 백그라운드 태스크로 넘겨
응답 지연을 만들지 않는다.
"""

import asyncio
import logging
from datetime import datetime, timedelta

from app.services.collection_health import now_kst

logger = logging.getLogger(__name__)

# 점검 주기. 수집은 하루 2회뿐이라 10분이면 충분히 촘촘하다.
CHECK_INTERVAL = timedelta(minutes=10)

_last_check: datetime | None = None
# create_task 결과를 붙잡아 두지 않으면 GC로 태스크가 사라질 수 있다
_tasks: set[asyncio.Task] = set()


def should_check(
    last_check: datetime | None,
    now: datetime,
    interval: timedelta = CHECK_INTERVAL,
) -> bool:
    """점검 주기 판정(순수 함수). 한 번도 점검하지 않았으면 즉시 점검한다."""
    if last_check is None:
        return True
    return now - last_check >= interval


def _spawn(coro) -> None:
    task = asyncio.create_task(coro)
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def maybe_self_heal() -> None:
    """요청 처리 경로에서 호출. 점검 주기가 됐으면 백그라운드로 정체 확인."""
    global _last_check
    now = now_kst()
    if not should_check(_last_check, now):
        return
    _last_check = now

    # 순환 임포트 방지 — price_collector가 collection_health를 쓰고, 이 모듈도 쓴다
    from app.scheduler.price_collector import collect_if_stalled

    _spawn(collect_if_stalled("selfheal"))


def reset_for_tests() -> None:
    global _last_check
    _last_check = None
