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
  // 버튼은 44×44(터치 영역), 보이는 동그라미는 안쪽 [data-toggle-face]다.
  // 색과 글자는 face에만 칠한다 — 버튼에 칠하면 투명한 터치 여백까지 물든다.
  function paint(btn, on) {
    var face = btn.querySelector('[data-toggle-face]') || btn;
    face.textContent = on ? '✓' : '+';
    btn.setAttribute('aria-pressed', on ? 'true' : 'false');
    btn.setAttribute(
      'aria-label',
      (btn.dataset.itemName || '') + (on ? ' 장바구니에서 빼기' : ' 장바구니에 담기')
    );
    face.classList.toggle('bg-green-500', on);
    face.classList.toggle('text-white', on);
    face.classList.toggle('border-green-500', on);
    face.classList.toggle('text-gray-400', !on);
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
  /**
   * 한 줄 = 품목 링크 + 수량 스테퍼.
   *
   * 스테퍼는 링크 **밖**에 둔다. 안에 넣으면 중첩 인터랙티브가 돼
   * 키보드·스크린리더에서 깨진다(카드 담기 버튼과 같은 이유).
   */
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
    var qty = it.qty || 1;
    return (
      '<div class="flex items-center gap-2 px-4 py-2">' +
        '<a href="/items/' + it.code + '" class="flex-1 min-w-0 flex items-center justify-between gap-2 hover:opacity-70 transition-opacity">' +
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
        '</a>' +
        stepper(it, qty) +
        removeBtn(it) +
      '</div>'
    );
  }

  /**
   * 행에서 바로 빼기.
   *
   * 전에는 전체 목록까지 스크롤해 카드의 ✓를 눌러야 뺄 수 있었다. 담은
   * 자리에서 뺄 수 없으면 장바구니가 "내가 고친다"가 아니라 "쌓이기만 한다".
   *
   * **기호(×)가 아니라 단어를 쓴다.** 아이콘은 자주 쓰는·이미 학습된 동작에서
   * 이긴다. 빼기는 어쩌다 한 번 누르는 되돌리기 어려운 동작이라 해독이 필요한
   * 기호를 쓰면 처음 온 사람이 못 찾는다. 이 제품엔 이미 담기 ↔ 빼기라는
   * 말 짝이 있다.
   *
   * 수량 스테퍼와 **16px 띄운다**(행 gap 8 + ml-2). `+` 바로 옆에 파괴적
   * 동작을 붙이면 수량 올리다 품목이 사라진다.
   */
  function removeBtn(it) {
    return (
      '<button type="button" data-basket-remove="' + it.code + '"' +
        ' class="group ml-2 shrink-0 h-11 flex items-center" aria-label="' + it.name + ' 장바구니에서 빼기">' +
        '<span class="px-2 py-1 rounded-lg border border-gray-200 text-xs text-gray-400 transition-colors' +
        ' group-hover:border-red-300 group-hover:text-red-600 group-hover:bg-red-50">빼기</span>' +
      '</button>'
    );
  }

  /** `− 1 +`. 수량은 'KAMIS 기본 단위 × 개수'다 — 단위 변환은 하지 않는다. */
  function stepper(it, qty) {
    return (
      '<div class="flex items-center shrink-0" data-qty-box="' + it.code + '">' +
        stepBtn(it, -1, qty <= 1) +
        '<span class="w-5 text-center text-xs font-semibold text-gray-600 tabular-nums"' +
          ' data-qty-value="' + it.code + '" aria-label="' + it.name + ' 수량 ' + qty + '개">' + qty + '</span>' +
        stepBtn(it, 1, qty >= S.MAX_QTY) +
      '</div>'
    );
  }

  /**
   * 수량 버튼 한 개.
   *
   * 보이는 네모는 28px인데 **누를 수 있는 영역은 36×44**다. 장보면서 한 손으로
   * 쓰는 화면에서 24px 타깃은 오탭이 난다(HIG 44pt·Material 48dp 권고).
   * 시각적으로 키우면 장바구니가 버튼밭이 되므로 터치 영역만 키운다.
   */
  function stepBtn(it, dir, disabled) {
    var label = it.name + (dir < 0 ? ' 수량 줄이기' : ' 수량 늘리기');
    return (
      '<button type="button" class="group w-9 h-11 flex items-center justify-center disabled:opacity-30"' +
        ' data-qty-step="' + dir + '" data-code="' + it.code + '"' + (disabled ? ' disabled' : '') +
        ' aria-label="' + label + '">' +
        '<span class="w-7 h-7 rounded-md border border-gray-200 text-gray-500 text-sm leading-none' +
          ' flex items-center justify-center group-enabled:group-hover:border-gray-400">' +
          (dir < 0 ? '−' : '+') +
        '</span>' +
      '</button>'
    );
  }

  /**
   * 절약액 요약 — "작년 이맘때 얼마였고 지금 얼마인가".
   *
   * 기준은 작년 **같은 날** 가격이다("평년"이 아니다 — 그 필드는 API에 없다).
   * 합산에서 빠진 품목 수를 반드시 같이 말한다. 말하지 않으면 적게 나온
   * 합계가 "싸졌다"로 읽힌다.
   */
  function savingsHtml(sv) {
    if (!sv) return '';
    var won = function (n) { return Math.round(n).toLocaleString('ko-KR') + '원'; };
    var diff = Math.round(sv.diff);
    var verdict, tone;
    if (diff > 0) {
      verdict = '약 ' + won(diff) + ' 저렴';
      tone = 'text-blue-600';
    } else if (diff < 0) {
      verdict = '약 ' + won(-diff) + ' 비쌈';
      tone = 'text-red-500';
    } else {
      verdict = '작년과 비슷';
      tone = 'text-gray-500';
    }
    return (
      '<div class="px-4 py-3 bg-gray-50 border-b border-gray-100">' +
        '<p class="text-xs text-gray-500">작년 이맘때 ' + won(sv.baseline_total) +
          ' → 지금 <span class="font-semibold text-gray-700">' + won(sv.current_total) + '</span></p>' +
        '<p class="text-sm font-bold mt-0.5 ' + tone + '">' + verdict + '</p>' +
        '<p class="text-[11px] text-gray-400 mt-1">' + sv.counted + '개 품목 합산' +
          (sv.excluded ? ' · ' + sv.excluded + '개 제외 (오래된 가격·작년 자료 없음)' : '') +
        '</p>' +
      '</div>'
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

  // ── 수량 조절 ──────────────────────────────────────────────
  // 합산은 서버가 한다(계산 규칙이 두 곳에 있으면 금액이 서로 달라진다).
  // 그래서 수량을 바꾸면 다시 불러오되, 연타마다 쏘지 않도록 묶는다.
  var qtyTimer = null;
  var reported = false;   // view_basket은 한 화면에 한 번만

  function bumpQty(code, step) {
    var next = S.setQty(code, S.getQty(code) + step);
    // 숫자는 즉시 반영한다 — 서버 응답을 기다리면 버튼이 먹통처럼 느껴진다
    document.querySelectorAll('[data-qty-value="' + code + '"]').forEach(function (el) {
      el.textContent = next;
    });
    document.querySelectorAll('[data-qty-box="' + code + '"] [data-qty-step]').forEach(function (b) {
      var dir = Number(b.dataset.qtyStep);
      b.disabled = (dir < 0 && next <= 1) || (dir > 0 && next >= S.MAX_QTY);
    });
    track('basket_qty_change', { item_code: code, qty: next });

    if (qtyTimer) clearTimeout(qtyTimer);
    qtyTimer = setTimeout(function () { render({ keepContent: true }); }, 300);
  }

  function bindRow(root) {
    root.querySelectorAll('[data-qty-step]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        bumpQty(btn.dataset.code, Number(btn.dataset.qtyStep));
      });
    });
    root.querySelectorAll('[data-basket-remove]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        var code = btn.dataset.basketRemove;
        S.removeFromWatchlist(code);
        track('remove_watchlist', { item_code: code, source: 'basket' });
        // 전체 목록의 담기 버튼도 같이 꺼야 두 화면이 서로 다른 말을 하지 않는다
        document.querySelectorAll('.basket-toggle[data-code="' + code + '"]')
          .forEach(function (b) { paint(b, false); });
        render();
      });
    });
  }

  /** `opts.keepContent` — 수량 변경 후 재조회. 화면을 비우지 않아 깜빡이지 않는다. */
  function render(opts) {
    var box = document.getElementById('my-basket');
    if (!box) return;
    var keep = !!(opts && opts.keepContent);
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
    if (!keep) body.innerHTML = '<p class="px-4 py-4 text-sm text-gray-400">불러오는 중…</p>';

    var url = '/api/prices/batch?codes=' + encodeURIComponent(codes.join(','));
    var region = currentRegion();
    if (region) url += '&region=' + encodeURIComponent(region);
    var qty = S.qtyParam(codes);
    if (qty) url += '&qty=' + encodeURIComponent(qty);

    fetch(url)
      .then(function (r) { return r.json(); })
      .then(function (data) {
        var items = (data && data.items) || [];
        if (!items.length) {
          body.innerHTML = '<p class="px-4 py-4 text-sm text-gray-400">담은 품목의 가격을 불러오지 못했어요.</p>';
          return;
        }
        body.innerHTML = savingsHtml(data.savings) + groupedHtml(items);
        bindRow(body);
        if (!reported) {
          reported = true;
          track('view_basket', { count: items.length });
        }
      })
      .catch(function () {
        if (!keep) body.innerHTML = '<p class="px-4 py-4 text-sm text-gray-400">가격을 불러오지 못했어요.</p>';
      });
  }

  document.addEventListener('DOMContentLoaded', function () {
    bindToggles();
    render();
  });
})();
