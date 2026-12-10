"""storage.js 동작 검사 — node로 직접 실행한다.

브라우저 저장은 **차단 환경에서 읽기만 해도 throw**한다. 그걸 감싸지 않으면
담기 버튼이 먹통이 되고, 최악엔 그 아래 스크립트가 통째로 죽는다.
계획서가 "모두 try/catch"를 명시한 이유다.
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

STORAGE_JS = Path(__file__).parent.parent / "app" / "static" / "js" / "storage.js"

pytestmark = pytest.mark.skipif(
    shutil.which("node") is None, reason="node 없음 — JS 테스트 건너뜀"
)


def run_js(body: str, *, blocked: bool = False) -> dict:
    """storage.js를 로드하고 body를 실행한 뒤 result를 JSON으로 돌려받는다."""
    fake_storage = (
        """
        const boom = () => { throw new Error('blocked'); };
        global.window = { localStorage: { getItem: boom, setItem: boom, removeItem: boom } };
        """
        if blocked
        else """
        global.window = { localStorage: (() => { let s = {};
          return { getItem: k => (k in s ? s[k] : null),
                   setItem: (k, v) => { s[k] = String(v); },
                   removeItem: k => { delete s[k]; } }; })() };
        """
    )
    script = f"""
    {fake_storage}
    require({str(STORAGE_JS)!r});
    const S = window.eolmaniStorage;
    const result = (() => {{ {body} }})();
    console.log(JSON.stringify(result));
    """
    out = subprocess.run(
        ["node", "-e", script], capture_output=True, text=True, timeout=20
    )
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


# ── 기본 동작 ─────────────────────────────────────────────────────

def test_starts_empty() -> None:
    assert run_js("return { list: S.getWatchlist() };")["list"] == []


def test_add_and_remove() -> None:
    r = run_js("""
        S.addToWatchlist('apple');
        S.addToWatchlist('onion');
        const after_add = S.getWatchlist();
        S.removeFromWatchlist('apple');
        return { after_add, after_remove: S.getWatchlist() };
    """)
    assert r["after_add"] == ["apple", "onion"]
    assert r["after_remove"] == ["onion"]


def test_duplicate_is_ignored() -> None:
    r = run_js("""
        S.addToWatchlist('apple'); S.addToWatchlist('apple');
        return { list: S.getWatchlist() };
    """)
    assert r["list"] == ["apple"]


def test_respects_max_items() -> None:
    """batch API 상한(30)과 같아야 한다 — 넘으면 조회가 잘린다."""
    r = run_js("""
        for (let i = 0; i < 40; i++) S.addToWatchlist('item' + i);
        return { n: S.getWatchlist().length, max: S.MAX_ITEMS };
    """)
    assert r["max"] == 30
    assert r["n"] == 30


def test_corrupted_value_falls_back_to_empty() -> None:
    """저장값이 깨졌다고 페이지가 죽으면 안 된다."""
    r = run_js("""
        window.localStorage.setItem('eolmani.watchlist', '{{{not json');
        return { list: S.getWatchlist() };
    """)
    assert r["list"] == []


def test_non_array_value_falls_back() -> None:
    r = run_js("""
        window.localStorage.setItem('eolmani.watchlist', '"apple"');
        return { list: S.getWatchlist() };
    """)
    assert r["list"] == []


def test_region_roundtrip() -> None:
    r = run_js("S.setRegion('1101'); return { region: S.getRegion() };")
    assert r["region"] == "1101"


# ── 차단 환경 ─────────────────────────────────────────────────────

def test_blocked_storage_does_not_throw() -> None:
    """사생활 보호 모드에서도 담기가 동작해야 한다 (세션 한정이라도)."""
    r = run_js("""
        const ok = S.addToWatchlist('apple');
        return { ok, list: S.getWatchlist(), persistent: S.isPersistent() };
    """, blocked=True)
    assert r["persistent"] is False
    assert r["ok"] is True
    assert r["list"] == ["apple"]


def test_blocked_storage_region() -> None:
    r = run_js("""
        S.setRegion('2100');
        return { region: S.getRegion() };
    """, blocked=True)
    assert r["region"] == "2100"
