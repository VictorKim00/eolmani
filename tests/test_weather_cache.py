"""날씨 조회 실패 시 백오프 검사.

Open-Meteo가 응답하지 않으면 실패 경로가 캐시 만료를 갱신하지 않아, 들어오는
모든 홈 요청이 타임아웃까지 기다렸다 실패했다. 홈 응답이 0.6초에서 9초로
늘어난 실제 원인. 날씨는 보조 정보이므로 잠깐 비는 편이 낫다.
"""

import asyncio
from datetime import timedelta

import pytest

from app.services import weather_client


@pytest.fixture(autouse=True)
def clear_cache():
    weather_client._cache.clear()
    yield
    weather_client._cache.clear()


def _fail_always(monkeypatch):
    calls = []

    class BoomClient:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, *a, **k):
            calls.append(1)
            raise TimeoutError()

    monkeypatch.setattr(weather_client.httpx, "AsyncClient", BoomClient)
    return calls


def test_failure_is_not_retried_on_every_request(monkeypatch) -> None:
    calls = _fail_always(monkeypatch)
    for _ in range(5):
        assert asyncio.run(weather_client.fetch_forecast(37.5, 127.0)) == []
    assert len(calls) == 1, "실패 후에도 매 요청마다 외부 API를 다시 때리고 있습니다"


def test_backoff_expires(monkeypatch) -> None:
    calls = _fail_always(monkeypatch)
    asyncio.run(weather_client.fetch_forecast(37.5, 127.0))
    # 백오프 기간이 지난 것처럼 만료 시각을 과거로 돌린다
    key = next(iter(weather_client._cache))
    data, _ = weather_client._cache[key]
    weather_client._cache[key] = (data, weather_client.datetime.now() - timedelta(seconds=1))
    asyncio.run(weather_client.fetch_forecast(37.5, 127.0))
    assert len(calls) == 2


def test_backoff_is_short_enough_to_recover() -> None:
    """정상 캐시(1시간)만큼 길게 잡으면 날씨가 한참 비어 보인다."""
    assert weather_client.FAILURE_BACKOFF <= timedelta(minutes=10)
    assert weather_client.FAILURE_BACKOFF < weather_client.CACHE_TTL


def test_timeout_is_short() -> None:
    """보조 위젯 하나가 페이지 전체를 오래 잡아두면 안 된다."""
    assert weather_client.REQUEST_TIMEOUT <= 5.0
