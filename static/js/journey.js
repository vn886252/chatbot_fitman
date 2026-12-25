/* ===================================================================
   FITMAN: GHI HÀNH TRÌNH KHÁCH TRÊN WEB (của shop, không gửi cho bên thứ 3)
   Mỗi bước khách làm (vào trang, kéo tới mục nào, xem mẫu, thêm giỏ, bắt đầu đặt,
   bấm Messenger...) được gửi về /api/track theo lô. Không ghi tên, SĐT, địa chỉ.
   Ghi nguồn: utm + id quảng cáo (fm_cid, fm_asid, fm_aid) + fbclid -> _fbc, _fbp của Pixel.
   Chủ shop tự tắt ghi trên máy mình: mở web với ?fm_notrack=1 (bật lại: ?fm_notrack=0).
   =================================================================== */
(function () {
  'use strict';
  if (window.fmJourney) return;

  var ENDPOINT = '/api/track';
  var SESSION_MIN = 30;
  var SECTIONS = ['catalog', 'pricing-calc', 'size-finder', 'fabric-specs', 'feedbacks', 'faq'];
  var SRC_KEYS = { utm_source: 'utm_source', utm_medium: 'utm_medium', utm_campaign: 'utm_campaign',
                   utm_term: 'utm_term', utm_content: 'utm_content', fm_cid: 'campaign_id',
                   fm_asid: 'adset_id', fm_aid: 'ad_id', fbclid: 'fbclid' };
  var FAST = { page_view: 1, add_to_cart: 1, begin_checkout: 1, messenger_click: 1, call_click: 1, add_click: 1 };
  var mem = {};

  function store(k, v) {
    try {
      if (v === undefined) return localStorage.getItem(k);
      localStorage.setItem(k, v);
    } catch (e) {
      if (v === undefined) return mem[k] || null;
      mem[k] = v;
    }
    return v;
  }
  function rid() {
    var r = '';
    try {
      var a = new Uint8Array(9);
      crypto.getRandomValues(a);
      for (var i = 0; i < a.length; i++) r += (a[i] % 36).toString(36);
    } catch (e) { r = Math.random().toString(36).slice(2, 11); }
    return Date.now().toString(36) + '-' + r;
  }
  function cookie(name) {
    var m = document.cookie.match(new RegExp('(?:^|; )' + name + '=([^;]*)'));
    return m ? decodeURIComponent(m[1]) : '';
  }

  var q;
  try { q = new URLSearchParams(location.search); } catch (e) { q = { get: function () { return null; } }; }

  var nt = q.get('fm_notrack');
  if (nt === '1') store('fm_notrack', '1');
  if (nt === '0') store('fm_notrack', '0');
  var disabled = store('fm_notrack') === '1' || /^\/admin/.test(location.pathname);

  // Nguồn của lượt vào này (đọc trên link)
  var urlSrc = {};
  var hasSrc = false;
  Object.keys(SRC_KEYS).forEach(function (k) {
    var v = (q.get(k) || '').slice(0, 150);
    if (v) { urlSrc[SRC_KEYS[k]] = v; hasSrc = true; }
  });

  // _fbc theo chuẩn Meta: fb.1.<thời điểm bấm>.<fbclid> (để sau này gửi đơn về Meta khớp được)
  var fbc = cookie('_fbc');
  if (urlSrc.fbclid && fbc.split('.').slice(3).join('.') !== urlSrc.fbclid) {
    fbc = 'fb.1.' + Date.now() + '.' + urlSrc.fbclid;
    try {
      document.cookie = '_fbc=' + encodeURIComponent(fbc) + '; max-age=' + 90 * 86400 + '; path=/; SameSite=Lax';
    } catch (e) {}
  }

  // Người xem (giữ lâu) + phiên (30 phút không làm gì thì là phiên mới, bấm quảng cáo mới cũng là phiên mới)
  var vid = store('fm_vid');
  if (!vid || !/^[A-Za-z0-9_-]{6,40}$/.test(vid)) vid = store('fm_vid', rid());
  var now = Date.now();
  var ses = null;
  try { ses = JSON.parse(store('fm_ses') || 'null'); } catch (e) { ses = null; }
  var srcSig = hasSrc ? [urlSrc.ad_id, urlSrc.utm_campaign, urlSrc.utm_content, urlSrc.fbclid].join('|') : '';
  if (!ses || !ses.id || now - (ses.last || 0) > SESSION_MIN * 60000 || (srcSig && srcSig !== ses.sig)) {
    var ref = '';
    try {
      var rh = document.referrer ? new URL(document.referrer).hostname : '';
      if (rh && rh !== location.hostname) ref = rh;
    } catch (e) {}
    ses = { id: rid(), start: now, landing: location.pathname.slice(0, 150), src: hasSrc ? urlSrc : {},
            sig: srcSig, ref: ref };
  }
  ses.last = now;
  store('fm_ses', JSON.stringify(ses));

  var ua = navigator.userAgent || '';
  var dev = /iPad|Tablet/i.test(ua) ? 't' : (/Mobi|Android|iPhone/i.test(ua) ? 'm' : 'd');
  var pagePid = (document.body && document.body.getAttribute('data-pid')) || '';

  var queue = [];
  var timer = null;

  function common() {
    return { v: 1, vid: vid, sid: ses.id, landing: ses.landing, ref: ses.ref || '', dev: dev,
             src: ses.src || {}, fbc: fbc || '', fbp: cookie('_fbp') };
  }
  function flush(leaving) {
    if (!queue.length || disabled) { queue = []; return; }
    var body = common();
    body.events = queue.splice(0, 40);
    var data = JSON.stringify(body);
    if (leaving) {
      // Lúc rời trang trình duyệt có thể bỏ rơi tin gửi: giữ lại, trang sau của web gửi lại (server bỏ id trùng)
      try {
        var pend = JSON.parse(store('fm_pend') || '[]');
        pend.push(data);
        store('fm_pend', JSON.stringify(pend.slice(-5)));
      } catch (e) {}
    }
    var ok = false;
    try {
      if (navigator.sendBeacon) ok = navigator.sendBeacon(ENDPOINT, data);  // chuỗi = text/plain, không cần hỏi trước CORS
    } catch (e) { ok = false; }
    if (!ok) {
      try {
        fetch(ENDPOINT, { method: 'POST', body: data, keepalive: true, headers: { 'Content-Type': 'text/plain' } });
      } catch (e) {}
    }
    if (queue.length) flush(leaving);
  }
  function resendPending() {
    var pend = [];
    try { pend = JSON.parse(store('fm_pend') || '[]'); } catch (e) {}
    if (!pend.length) return;
    store('fm_pend', '[]');
    pend.forEach(function (data) {
      try { fetch(ENDPOINT, { method: 'POST', body: data, keepalive: true, headers: { 'Content-Type': 'text/plain' } }); } catch (e) {}
    });
  }
  function track(ev, p) {
    if (disabled) return;
    var e = { id: rid(), ev: ev, ts: Date.now(), path: location.pathname.slice(0, 150) };
    if (p) for (var k in p) if (p[k] !== undefined && p[k] !== null && p[k] !== '') e[k] = p[k];
    queue.push(e);
    try { ses.last = Date.now(); store('fm_ses', JSON.stringify(ses)); } catch (x) {}
    clearTimeout(timer);
    // Bước quan trọng gửi ngay (khách có thể rời trang liền sau đó), còn lại gom 4 giây 1 lần
    timer = setTimeout(flush, FAST[ev] ? 300 : 4000);
  }

  // Sự kiện Pixel của app.js (fmTrack) đổ luôn vào hành trình
  function fromPixel(name, params) {
    params = params || {};
    var ids = params.content_ids || [];
    if (name === 'ViewContent') track('product_view', { pid: ids[0] || '', val: params.value });
    else if (name === 'AddToCart') track('add_to_cart', { pid: ids[0] || '', val: params.value });
    else if (name === 'InitiateCheckout') track('begin_checkout', { val: params.value, n: params.num_items, pids: ids.slice(0, 20) });
  }

  window.fmJourney = {
    track: track, fromPixel: fromPixel, flush: flush,
    ids: function () { return disabled ? null : { vid: vid, sid: ses.id, fbc: fbc || '', fbp: cookie('_fbp') }; }
  };
  if (disabled) return;

  resendPending();
  track('page_view', { title: (document.title || '').slice(0, 80) });
  if (pagePid) track('product_view', { pid: pagePid });

  // Kéo trang tới 25 / 50 / 75 / 100%
  var marks = {};
  var scrollT = null;
  function onScroll() {
    if (scrollT) return;
    scrollT = setTimeout(function () {
      scrollT = null;
      var h = document.documentElement.scrollHeight - window.innerHeight;
      var pct = h > 0 ? Math.round(100 * window.scrollY / h) : 100;
      [25, 50, 75, 100].forEach(function (m) {
        if (pct >= m - 2 && !marks[m]) { marks[m] = 1; track('scroll', { pct: m }); }
      });
    }, 400);
  }
  window.addEventListener('scroll', onScroll, { passive: true });

  // Khách nhìn thấy mục nào của trang chủ
  function watchSections() {
    if (!('IntersectionObserver' in window)) return;
    var seen = {};
    var steps = [];
    for (var i = 0; i <= 20; i++) steps.push(i / 20);
    var io = new IntersectionObserver(function (entries) {
      entries.forEach(function (en) {
        var id = en.target.id;
        // Thấy 1/4 mục, hoặc mục dài hơn màn hình chiếm 40% màn hình
        var need = Math.min(en.boundingClientRect.height * 0.25, window.innerHeight * 0.4);
        if (en.isIntersecting && en.intersectionRect.height >= need && !seen[id]) {
          seen[id] = 1; track('section_view', { sec: id }); io.unobserve(en.target);
        }
      });
    }, { threshold: steps });
    SECTIONS.forEach(function (id) {
      var el = document.getElementById(id);
      if (el && el.offsetParent !== null) io.observe(el);
    });
  }

  // Bấm Messenger / gọi / Zalo, đổi tab danh mục, tìm kiếm, tư vấn size
  document.addEventListener('click', function (e) {
    var t = e.target;
    if (!t || !t.closest) return;
    var a = t.closest('a[href]');
    if (a) {
      var href = a.getAttribute('href') || '';
      var card = a.closest('[data-id]');
      var pid = (card && card.getAttribute('data-id')) || pagePid;
      if (/m\.me\/|messenger\.com/i.test(href)) {
        track('messenger_click', { pid: pid, where: (a.className || '').toString().slice(0, 60) });
      } else if (/^tel:|zalo\.me/i.test(href)) {
        track('call_click', { pid: pid, where: /zalo/i.test(href) ? 'zalo' : 'tel' });
      } else if (/[?&]add=/.test(href) && pagePid) {
        track('add_click', { pid: pagePid });
      }
      return;
    }
    var tab = t.closest('.tab-btn[data-category]');
    if (tab) track('tab_click', { q: tab.getAttribute('data-category') });
  }, true);

  var searchT = null;
  document.addEventListener('input', function (e) {
    var t = e.target;
    if (!t || !t.id) return;
    if (t.id === 'catalogSearchInput') {
      clearTimeout(searchT);
      searchT = setTimeout(function () {
        var v = (t.value || '').trim().slice(0, 40);
        if (v.length >= 2) track('search', { q: v });
      }, 1500);
    } else if ((t.id === 'heightSlider' || t.id === 'weightSlider') && !marks.sf) {
      marks.sf = 1;
      track('size_finder');
    }
  }, true);

  // Thời gian xem thật (chỉ tính lúc tab đang mở)
  var visibleSince = document.visibilityState === 'visible' ? Date.now() : 0;
  var activeMs = 0;
  function leave() {
    if (visibleSince) { activeMs += Date.now() - visibleSince; visibleSince = 0; }
    if (activeMs > 500) track('leave', { dur: Math.round(activeMs / 1000), pct: Math.max(0, Object.keys(marks).filter(function (k) { return k !== 'sf'; }).map(Number).reduce(function (a, b) { return Math.max(a, b); }, 0)) });
    activeMs = 0;
    clearTimeout(timer);
    flush(true);
  }
  document.addEventListener('visibilitychange', function () {
    if (document.visibilityState === 'hidden') leave();
    else visibleSince = Date.now();
  });
  window.addEventListener('pagehide', leave);

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', watchSections);
  else watchSections();
})();
