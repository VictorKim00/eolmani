/**
 * 브라우저 저장 — 관심 품목(장바구니)과 지역.
 *
 * localStorage는 사생활 보호 모드·차단 환경에서 **읽기만 해도 throw**한다.
 * 그래서 모든 접근을 감싼다. 저장이 안 되더라도 페이지는 정상 동작해야 하고,
 * 그 경우 "이번 세션에서만 담긴 것처럼" 보이게 메모리로 대체한다.
 */
(function (global) {
  'use strict';

  var WATCHLIST_KEY = 'eolmani.watchlist';
  var QTY_KEY = 'eolmani.basket_qty';
  var REGION_KEY = 'eolmani.region';
  var MAX_ITEMS = 30;   // batch API 상한과 같다
  var MAX_QTY = 99;     // 서버 basket_service.MAX_QTY와 같다

  // localStorage를 못 쓰는 환경의 대체 저장소. 새로고침하면 사라지지만,
  // 담기 버튼이 먹통처럼 보이는 것보다 낫다.
  var memory = {};
  var usable = null;

  function canUse() {
    if (usable !== null) return usable;
    try {
      var probe = '__eolmani_probe__';
      global.localStorage.setItem(probe, '1');
      global.localStorage.removeItem(probe);
      usable = true;
    } catch (e) {
      usable = false;
    }
    return usable;
  }

  function readRaw(key) {
    if (!canUse()) return memory[key] || null;
    try { return global.localStorage.getItem(key); } catch (e) { return memory[key] || null; }
  }

  function writeRaw(key, value) {
    memory[key] = value;
    if (!canUse()) return false;
    try { global.localStorage.setItem(key, value); return true; } catch (e) { return false; }
  }

  /** 담은 품목 코드 배열. 저장값이 깨졌으면 빈 배열로 되돌린다. */
  function getWatchlist() {
    var raw = readRaw(WATCHLIST_KEY);
    if (!raw) return [];
    try {
      var parsed = JSON.parse(raw);
      if (!Array.isArray(parsed)) return [];
      // 문자열만, 중복 없이, 상한까지
      var seen = {};
      var out = [];
      for (var i = 0; i < parsed.length; i++) {
        var c = parsed[i];
        if (typeof c !== 'string' || !c || seen[c]) continue;
        seen[c] = true;
        out.push(c);
        if (out.length >= MAX_ITEMS) break;
      }
      return out;
    } catch (e) {
      return [];
    }
  }

  function saveWatchlist(list) {
    writeRaw(WATCHLIST_KEY, JSON.stringify(list.slice(0, MAX_ITEMS)));
    return list;
  }

  /** 담기. 이미 있으면 그대로. 상한을 넘으면 담지 않고 false. */
  function addToWatchlist(code) {
    if (!code) return false;
    var list = getWatchlist();
    if (list.indexOf(code) !== -1) return true;
    if (list.length >= MAX_ITEMS) return false;
    list.push(code);
    saveWatchlist(list);
    return true;
  }

  function removeFromWatchlist(code) {
    var list = getWatchlist();
    var idx = list.indexOf(code);
    if (idx === -1) return false;
    list.splice(idx, 1);
    saveWatchlist(list);
    // 수량만 남으면, 나중에 다시 담았을 때 "3개"가 되살아난다
    setQty(code, 1);
    return true;
  }

  function isInWatchlist(code) {
    return getWatchlist().indexOf(code) !== -1;
  }

  // ── 수량 ───────────────────────────────────────────────────
  // 1은 저장하지 않는다(기본값) — 저장값이 담은 품목 수만큼 커지는 걸 막는다.

  function getQtyMap() {
    var raw = readRaw(QTY_KEY);
    if (!raw) return {};
    try {
      var parsed = JSON.parse(raw);
      if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return {};
      var out = {};
      Object.keys(parsed).forEach(function (code) {
        var n = parseInt(parsed[code], 10);
        if (code && n > 1) out[code] = Math.min(n, MAX_QTY);
      });
      return out;
    } catch (e) {
      return {};
    }
  }

  function getQty(code) {
    return getQtyMap()[code] || 1;
  }

  /** 수량 저장. 1 이하면 지운다. 반환값은 실제로 저장된 수량(상한 적용). */
  function setQty(code, n) {
    if (!code) return 1;
    var map = getQtyMap();
    var val = Math.max(1, Math.min(parseInt(n, 10) || 1, MAX_QTY));
    if (val === 1) {
      delete map[code];
    } else {
      map[code] = val;
    }
    writeRaw(QTY_KEY, JSON.stringify(map));
    return val;
  }

  /** `codes` 순서대로 `"code:개수"`를 이어 batch API에 보낼 문자열. 전부 1이면 빈 문자열. */
  function qtyParam(codes) {
    var map = getQtyMap();
    return codes
      .filter(function (c) { return map[c]; })
      .map(function (c) { return c + ':' + map[c]; })
      .join(',');
  }

  function getRegion() {
    return readRaw(REGION_KEY) || '';
  }

  function setRegion(code) {
    return writeRaw(REGION_KEY, code || '');
  }

  global.eolmaniStorage = {
    getWatchlist: getWatchlist,
    addToWatchlist: addToWatchlist,
    removeFromWatchlist: removeFromWatchlist,
    isInWatchlist: isInWatchlist,
    getQty: getQty,
    setQty: setQty,
    qtyParam: qtyParam,
    getRegion: getRegion,
    setRegion: setRegion,
    isPersistent: canUse,
    MAX_ITEMS: MAX_ITEMS,
    MAX_QTY: MAX_QTY,
  };
})(window);
