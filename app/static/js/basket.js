/**
 * 내 장바구니 — 담기 토글과 홈 최상단 요약.
 *
 * 서버는 누가 뭘 담았는지 모른다(localStorage). 그래서 버튼의 초기 상태도,
 * 장바구니 섹션의 내용도 전부 브라우저에서 채운다.
 */
(function () {
  'use strict';

  var S = window.eolmaniStorage;
  if (!S) return;

  var SIGNAL = {
    green:  { emoji: '🟢', label: '지금 사세요',    order: 0 },
    yellow: { emoji: '🟡', label: '괜찮은 가격',    order: 1 },
    red:    { emoji: '🔴', label: '기다려도 돼요',  order: 2 },
  };
  var UNKNOWN = { emoji: '⚪', label: '판단 불가',  order: 3 };

  function track(name, params) {
    if (window.trackEvent) window.trackEvent(name, params || {});
  }

  function currentRegion() {
    var p = new URLSearchParams(window.location.search).get('region');
    return p === null ? S.getRegion() : p;
  }

  // ── 담기 버튼 ──────────────────────────────────────────────
  function paint(btn, on) {
    btn.textContent = on ? '✓' : '+';
    btn.setAttribute('aria-pressed', on ? 'true' : 'false');
    btn.setAttribute(
      'aria-label',
      (btn.dataset.itemName || '') + (on ? ' 장바구니에서 빼기' : ' 장바구니에 담기')
    );
    btn.classList.toggle('bg-green-500', on);
    btn.classList.toggle('text-white', on);
    btn.classList.toggle('border-green-500', on);
    btn.classList.toggle('text-gray-400', !on);
  }

  function bindToggles(root) {
    (root || document).querySelectorAll('.basket-toggle').forEach(function (btn) {
      paint(btn, S.isInWatchlist(btn.dataset.code));
      if (btn.dataset.bound) return;
      btn.dataset.bound = '1';
      btn.addEventListener('click', function (e) {
        // 카드 링크로 이동하지 않게 막는다
        e.preventDefault();
        e.stopPropagation();
        var code = btn.dataset.code;
        var on = S.isInWatchlist(code);
        if (on) {
          S.removeFromWatchlist(code);
          track('remove_watchlist', { item_code: code });
        } else {
          if (!S.addToWatchlist(code)) {
            alert('장바구니는 최대 ' + S.MAX_ITEMS + '개까지 담을 수 있어요.');
            return;
          }
          track('add_watchlist', { item_code: code });
        }
        document.querySelectorAll('.basket-toggle[data-code="' + code + '"]')
          .forEach(function (b) { paint(b, !on); });
        render();
      });
    });
  }

  // ── 홈 장바구니 섹션 ───────────────────────────────────────
  function card(it) {
    var stale = it.freshness === 'stale';
    // 연쇄 추정은 소수점을 만든다(4838.54...). 반올림하지 않으면 "4,838.541원"이 보인다.
    var price = it.price != null
      ? Math.round(Number(it.price)).toLocaleString('ko-KR') + '원'
      : '—';
    var unit = it.unit ? ' / ' + it.unit : '';
    var sub;
    if (stale) {
      sub = '마지막 조사 ' + (it.last_date || '-');
    } else if (it.vs_last_year_pct != null) {
      var v = it.vs_last_year_pct;
      sub = '작년 이맘때보다 ' + (v > 0 ? '+' : '') + v.toFixed(1) + '%';
    } else {
      sub = '';
    }
    return (
      '<a href="/items/' + it.code + '" class="flex items-center justify-between gap-2 px-4 py-3 hover:bg-gray-50 transition-colors">' +
        // 신호 이모지는 그룹 머리말이 이미 말한다. 행마다 반복하면 소음이다.
        '<div class="min-w-0">' +
          '<span class="font-semibold text-gray-800 text-sm truncate">' + it.name + '</span>' +
        '</div>' +
        '<div class="text-right shrink-0">' +
          '<div class="text-sm font-bold text-gray-800">' + price +
            '<span class="font-normal text-gray-400 text-[11px]">' + unit + '</span></div>' +
          (sub ? '<div class="text-[11px] ' + (!stale && it.vs_last_year_pct != null
              ? (it.vs_last_year_pct > 0 ? 'text-red-400' : 'text-blue-400')
              : 'text-gray-400') + '">' + sub + '</div>' : '') +
        '</div>' +
      '</a>'
    );
  }

  function emptyState(staples) {
    var chips = staples.map(function (s) {
      return '<button type="button" class="staple-chip rounded-full border border-gray-200 px-3 py-1 text-xs text-gray-600 hover:border-gray-400" data-code="' + s.code + '">+ ' + s.name + '</button>';
    }).join(' ');
    return (
      '<div class="px-4 py-4">' +
        '<p class="text-sm text-gray-500 mb-2">자주 사는 품목을 담아보세요. 다음에 오면 맨 위에 보여드려요.</p>' +
        '<div class="flex flex-wrap gap-1.5">' + chips + '</div>' +
      '</div>'
    );
  }

  /**
   * 신호별로 묶어서 보여준다.
   *
   * 정렬만 하면 "뭘 사고 뭘 미룰지"가 한눈에 안 들어온다. 장바구니의 목적은
   * 가격 나열이 아니라 **오늘의 결정**이라, 머리말로 행동을 먼저 말한다.
   * 비어 있는 그룹은 쓰지 않는다 — 3개 담았는데 머리말이 4개면 소음이다.
   */
  function groupedHtml(items) {
    var order = ['green', 'yellow', 'red', 'unknown'];
    var buckets = { green: [], yellow: [], red: [], unknown: [] };
    items.forEach(function (it) {
      (buckets[it.signal] ? buckets[it.signal] : buckets.unknown).push(it);
    });

    var heads = {
      green:   '🟢 지금 사세요',
      yellow:  '🟡 괜찮은 가격',
      red:     '🔴 기다려도 돼요',
      unknown: '⚠ 판단 불가 (오래된 가격)',
    };

    return order.filter(function (k) { return buckets[k].length; }).map(function (k) {
      return (
        '<div class="border-b border-gray-100 last:border-b-0">' +
          '<p class="px-4 pt-3 pb-1 text-[11px] font-semibold text-gray-500">' +
            heads[k] + ' <span class="text-gray-300 font-normal">' + buckets[k].length + '</span>' +
          '</p>' +
          '<div class="divide-y divide-gray-50">' + buckets[k].map(card).join('') + '</div>' +
        '</div>'
      );
    }).join('');
  }

  function render() {
    var box = document.getElementById('my-basket');
    if (!box) return;
    var body = box.querySelector('[data-basket-body]');
    var countEl = box.querySelector('[data-basket-count]');
    var codes = S.getWatchlist();

    if (!codes.length) {
      var staples = JSON.parse(box.dataset.staples || '[]');
      box.hidden = false;
      if (countEl) countEl.textContent = '';
      body.innerHTML = emptyState(staples);
      body.querySelectorAll('.staple-chip').forEach(function (chip) {
        chip.addEventListener('click', function () {
          S.addToWatchlist(chip.dataset.code);
          track('add_watchlist', { item_code: chip.dataset.code, source: 'staple_chip' });
          bindToggles();
          render();
        });
      });
      return;
    }

    box.hidden = false;
    if (countEl) countEl.textContent = codes.length + '개';
    body.innerHTML = '<p class="px-4 py-4 text-sm text-gray-400">불러오는 중…</p>';

    var url = '/api/prices/batch?codes=' + encodeURIComponent(codes.join(','));
    var region = currentRegion();
    if (region) url += '&region=' + encodeURIComponent(region);

    fetch(url)
      .then(function (r) { return r.json(); })
      .then(function (data) {
        var items = (data && data.items) || [];
        if (!items.length) {
          body.innerHTML = '<p class="px-4 py-4 text-sm text-gray-400">담은 품목의 가격을 불러오지 못했어요.</p>';
          return;
        }
        body.innerHTML = groupedHtml(items);
        track('view_basket', { count: items.length });
      })
      .catch(function () {
        body.innerHTML = '<p class="px-4 py-4 text-sm text-gray-400">가격을 불러오지 못했어요.</p>';
      });
  }

  document.addEventListener('DOMContentLoaded', function () {
    bindToggles();
    render();
  });
})();
