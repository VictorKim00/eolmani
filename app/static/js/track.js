/**
 * 분석 이벤트 래퍼.
 *
 * GA4를 직접 부르지 않고 이 함수를 거치게 해서, 나중에 다른 도구로 바꾸거나
 * 이벤트를 끄더라도 호출부를 고치지 않아도 되게 한다.
 * GA가 없거나(측정 ID 미설정·차단 확장프로그램) 실패해도 페이지는 그대로 돈다.
 */
(function () {
  'use strict';

  function trackEvent(name, params) {
    try {
      if (typeof window.gtag === 'function') {
        window.gtag('event', name, params || {});
      }
    } catch (e) {
      /* 분석 실패가 화면을 깨뜨리는 일은 없어야 한다 */
    }
  }

  window.trackEvent = trackEvent;

  // 제휴 링크 클릭 — 홈 히어로·품목 상세·명절 선물세트에 흩어져 있어
  // 각 링크에 핸들러를 다는 대신 위임으로 한 번에 잡는다.
  document.addEventListener(
    'click',
    function (e) {
      var a = e.target.closest && e.target.closest('a[href*="coupang.com"]');
      if (!a) return;
      trackEvent('click_affiliate', {
        item_code: a.dataset.itemCode || '',
        placement: a.dataset.placement || '',
        // 추적 링크(link.coupang.com)인지 검색 폴백인지 — 수수료 대상 구분용
        partner_link: a.href.indexOf('link.coupang.com') !== -1 ? 1 : 0,
      });
    },
    true
  );
})();
