"""외부 사망 감시 핑 — URL 조립과 안전성 검사.

우리 알림은 우리 코드가 돌아야 나간다. 컨테이너가 죽으면 알릴 주체가 없다.
핑은 그 반대 방향이라 우리가 완전히 죽어도 바깥에서 알아챈다.
"""

import asyncio

import httpx
import pytest

from app.config import settings
from app.services import heartbeat


@pytest.fixture
def ping_url(monkeypatch):
    url = "https://hc-ping.com/test-uuid"
    monkeypatch.setattr(settings, "healthcheck_ping_url", url)
    return url


def test_no_url_does_nothing(monkeypatch) -> None:
    monkeypatch.setattr(settings, "healthcheck_ping_url", "")
    assert asyncio.run(heartbeat.ping()) is False


def test_success_ping_hits_base_url(ping_url, monkeypatch) -> None:
    called = {}

    class FakeResp:
        def raise_for_status(self): pass

    class FakeClient:
        def __init__(self, **kw): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def get(self, url):
            called["url"] = url
            return FakeResp()

    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    assert asyncio.run(heartbeat.ping()) is True
    assert called["url"] == ping_url


def test_fail_suffix_is_appended(ping_url, monkeypatch) -> None:
    called = {}

    class FakeResp:
        def raise_for_status(self): pass

    class FakeClient:
        def __init__(self, **kw): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def get(self, url):
            called["url"] = url
            return FakeResp()

    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    asyncio.run(heartbeat.ping("/fail"))
    assert called["url"] == ping_url + "/fail"


def test_trailing_slash_does_not_double(monkeypatch) -> None:
    monkeypatch.setattr(settings, "healthcheck_ping_url", "https://hc-ping.com/uuid/")
    called = {}

    class FakeResp:
        def raise_for_status(self): pass

    class FakeClient:
        def __init__(self, **kw): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def get(self, url):
            called["url"] = url
            return FakeResp()

    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    asyncio.run(heartbeat.ping("/fail"))
    assert called["url"] == "https://hc-ping.com/uuid/fail"


def test_network_error_never_raises(ping_url, monkeypatch) -> None:
    """핑 실패가 수집을 멈춰선 안 된다."""
    class BoomClient:
        def __init__(self, **kw): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def get(self, url): raise httpx.ConnectError("boom")

    monkeypatch.setattr(httpx, "AsyncClient", BoomClient)
    assert asyncio.run(heartbeat.ping()) is False
