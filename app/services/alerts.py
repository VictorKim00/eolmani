"""
운영 알림 — 자동 복구가 **계속** 실패할 때만 사람을 부른다.

오늘 만든 4중 복구(스케줄·워치독·요청 기반 자가치유·재시작 캐치업)는 한두 번의
실패를 알아서 메운다. 그래서 매 실패마다 알리면 알림이 소음이 되고, 정작
진짜 장애일 때 무시하게 된다. 여기서는 **마지막 성공 수집이 36시간을 넘겼을
때만** 보내고, 같은 상황이 이어지면 6시간에 한 번으로 묶는다.

webhook URL은 Discord·Slack·Telegram을 한 번에 지원한다 — Discord는 "content",
Slack과 Telegram은 "text"를 읽고 서로의 키는 무시한다. 텔레그램은 chat_id를
쿼리스트링에 넣은 sendMessage URL을 쓰면 된다:
  https://api.telegram.org/bot<TOKEN>/sendMessage?chat_id=<ID>
URL이 비어 있으면 아무 일도 안 한다.
"""

import logging
from datetime import datetime, timedelta

import httpx

from app.config import settings
from app.services.freshness import KST

logger = logging.getLogger(__name__)

# 같은 장애로 반복해서 부르지 않는다
ALERT_COOLDOWN = timedelta(hours=6)
REQUEST_TIMEOUT = 5.0

# 알림 종류별로 쿨다운을 따로 센다. 전역 하나로 두면 품종 경고가 한 번 울린 뒤
# 6시간 동안 수집 장애 알림이 막힌다 — 정작 중요한 알림이 조용히 삼켜진다.
_last_sent: dict[str, datetime] = {}


def should_send(last_sent: datetime | None, now: datetime, cooldown: timedelta = ALERT_COOLDOWN) -> bool:
    """쿨다운 판정(순수 함수). 한 번도 안 보냈으면 보낸다."""
    if last_sent is None:
        return True
    return now - last_sent >= cooldown


async def notify(message: str, key: str = "default", force: bool = False) -> bool:
    """알림 전송. 보냈으면 True.

    key: 알림 종류. 쿨다운을 종류별로 따로 센다.
    force: 쿨다운 무시(테스트 전송용).

    알림 실패가 수집·응답을 막아선 안 되므로 예외는 전부 삼킨다.
    """
    url = settings.alert_webhook_url
    if not url:
        logger.info(f"[알림 미설정] {message}")
        return False

    now = datetime.now(KST)
    if not force and not should_send(_last_sent.get(key), now):
        logger.info(f"[알림 쿨다운/{key}] {message}")
        return False

    payload = {"content": message, "text": message}
    try:
        async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT) as client:
            resp = await client.post(url, json=payload)
            resp.raise_for_status()
        _last_sent[key] = now
        logger.info(f"[알림 전송/{key}] 완료")
        return True
    except Exception as e:
        logger.warning(f"[알림 실패] ({type(e).__name__}) {e}")
        return False


def reset_for_tests() -> None:
    _last_sent.clear()
