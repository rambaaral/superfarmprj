/* 사용 교육 새 교육자료(D032) 화면 동작 — hpc-training 0.13.1.
 * 원본 교육자료 스크립트를 페이지 나눔에 맞게 옮긴 것. 글자(연산 규모 설명 등)는 원본 그대로다.
 * 바뀐 점: 장 바꾸기(해시)는 실제 페이지 이동이 되어 뺐다(예전 주소 #ch1~#ch4는 해당 페이지로 보낸다, 4장은 D043).
 *          연산 규모 단추는 aria-pressed, 지금 목차 항목은 aria-current, 복사 결과는 화면 낭독기 알림으로도 알린다.
 * 0.13.1(D034): 상단 장 이동 막대·휴대폰 서랍을 뺐다(장 이동은 테마 왼쪽 메뉴). 세부 목차는 플러그인이 왼쪽 메뉴 아래로 옮기므로 문서 전체에서 찾는다.
 * 외부 요청 없음. */
(function () {
  'use strict';
  var root = document.querySelector('.hpc-edu');
  if (!root) return;
  var page = root.getAttribute('data-edu-page');

  // 예전 한 페이지 주소(#ch1 등)로 들어오면 해당 장 페이지로 보낸다.
  if (page === 'home' && /^#ch[1234]$/.test(window.location.hash || '')) {
    var slug = { ch1: 'supercomputer/', ch2: 'linux-cli/', ch3: 'pbs-alps/', ch4: 'python-r/' }[window.location.hash.slice(1)];
    window.location.replace(window.location.pathname.replace(/\/?$/, '/') + slug); return;
  }

  var progressBar = document.getElementById('reading-progress');
  var live = root.querySelector('[data-edu-live]');
  var tocLinks = Array.prototype.slice.call(document.querySelectorAll('.toc-link'));
  var secIds = tocLinks.map(function (a) { return a.getAttribute('data-section'); });

  function updateScrollUI() {
    var scrollTop = window.scrollY;
    var docHeight = document.documentElement.scrollHeight - window.innerHeight;
    var pct = docHeight > 0 ? Math.min(100, Math.max(0, (scrollTop / docHeight) * 100)) : 0;
    if (progressBar) progressBar.style.width = pct.toFixed(1) + '%';

    if (!secIds.length) return;
    var activeId = secIds[0];
    for (var i = 0; i < secIds.length; i++) {
      var el = document.getElementById(secIds[i]);
      if (el && el.getBoundingClientRect().top <= 140) activeId = secIds[i];
    }
    tocLinks.forEach(function (a) {
      var on = a.getAttribute('data-section') === activeId;
      a.classList.toggle('active', on);
      if (on) a.setAttribute('aria-current', 'location'); else a.removeAttribute('aria-current');
    });
  }
  window.addEventListener('scroll', updateScrollUI, { passive: true });
  window.addEventListener('resize', updateScrollUI);
  updateScrollUI();

  // 1장: 연산 규모(FLOPS) 체감 비교
  var flopsData = {
    pc: {
      unit: '~100 GFLOPS',
      power: '10¹¹ 회 / 초 (1천억 번)',
      desc: '일반 데스크톱·노트북 수준으로 문서 작업, 소규모 데이터 분석, 코드 문법 테스트에 적합합니다.',
      ratio: '기준 (1×)',
      width: '16%'
    },
    ws: {
      unit: '~10 TFLOPS',
      power: '10¹³ 회 / 초 (10조 번)',
      desc: '고성능 멀티코어 CPU와 GPU를 탑재한 연구실 워크스테이션으로 중소형 모델 학습과 단일 노드 연산을 수행합니다.',
      ratio: 'PC 대비 약 100×',
      width: '42%'
    },
    peta: {
      unit: '~10 PFLOPS',
      power: '10¹⁶ 회 / 초 (1경 번)',
      desc: '수천 개 노드가 고속 네트워크로 결합된 국가·기관급 슈퍼컴퓨터로 대규모 공학·기상 시뮬레이션을 처리합니다.',
      ratio: 'PC 대비 약 10만×',
      width: '74%'
    },
    exa: {
      unit: '1+ EFLOPS',
      power: '10¹⁸ 회 / 초 (100경 번)',
      desc: '최신 엑사스케일 슈퍼컴퓨터로 초고해상도 전지구 기후 예측과 초대형 AI 모델 학습을 수행합니다.',
      ratio: 'PC 대비 약 1천만×',
      width: '100%'
    }
  };
  var flopsBtns = Array.prototype.slice.call(root.querySelectorAll('.flops-btn'));
  function renderFlops(key) {
    var d = flopsData[key];
    if (!d) return;
    document.getElementById('flops-unit').textContent = d.unit;
    document.getElementById('flops-power').textContent = d.power;
    document.getElementById('flops-desc').textContent = d.desc;
    document.getElementById('flops-ratio').textContent = d.ratio;
    document.getElementById('flops-bar').style.width = d.width;
    flopsBtns.forEach(function (b) {
      var on = b.getAttribute('data-flops') === key;
      b.classList.toggle('active', on);
      b.setAttribute('aria-pressed', String(on));
    });
  }
  flopsBtns.forEach(function (btn) { btn.addEventListener('click', function () { renderFlops(btn.getAttribute('data-flops')); }); });

  // 1장: 암달의 법칙 그래프
  var sliderP = document.getElementById('slider-p');
  var sliderN = document.getElementById('slider-n');
  var MONO = 'ui-monospace, SFMono-Regular, Menlo, Consolas, Liberation Mono, monospace';
  function renderAmdahl() {
    var pPct = Number(sliderP.value);
    var P = pPct / 100;
    var N = Number(sliderN.value);

    var speedup = 1 / ((1 - P) + (P / N));
    var maxSpeedup = 1 / (1 - P);
    var efficiency = (speedup / N) * 100;

    document.getElementById('val-p').textContent = pPct + '%';
    document.getElementById('val-n').textContent = N + ' 코어';
    document.getElementById('stat-speedup').textContent = speedup.toFixed(2) + '×';
    document.getElementById('stat-max').textContent = maxSpeedup.toFixed(1) + '×';
    document.getElementById('stat-eff').textContent = efficiency.toFixed(1) + '%';
    sliderP.setAttribute('aria-valuetext', pPct + '%');
    sliderN.setAttribute('aria-valuetext', N + ' 코어');

    var padL = 52, padR = 24, padT = 24, padB = 40;
    var w = 520 - padL - padR;
    var h = 250 - padT - padB;
    var maxX = 256;
    var maxY = Math.max(20, Math.ceil(maxSpeedup * 1.15 / 10) * 10);
    var toX = function (x) { return padL + (x / maxX) * w; };
    var toY = function (y) { return padT + h - (y / maxY) * h; };

    var pts = [];
    for (var x = 1; x <= maxX; x += 3) {
      var y = 1 / ((1 - P) + (P / x));
      pts.push(toX(x).toFixed(1) + ',' + toY(y).toFixed(1));
    }
    pts.push(toX(maxX).toFixed(1) + ',' + toY(1 / ((1 - P) + P / maxX)).toFixed(1));

    var curX = toX(N), curY = toY(speedup), asymY = toY(maxSpeedup);
    var yTicks = [0, maxY * 0.25, maxY * 0.5, maxY * 0.75, maxY];
    var s = '';
    yTicks.forEach(function (t) {
      s += '<line x1="' + padL + '" y1="' + toY(t) + '" x2="' + (520 - padR) + '" y2="' + toY(t) + '" stroke="#D8DFE6" stroke-width="1"/>' +
        '<text x="' + (padL - 8) + '" y="' + (toY(t) + 4) + '" text-anchor="end" font-size="11" font-family="' + MONO + '" fill="#596674">' + Math.round(t) + '×</text>';
    });
    [1, 64, 128, 192, 256].forEach(function (t) {
      s += '<text x="' + toX(t) + '" y="' + (250 - 18) + '" text-anchor="middle" font-size="11" font-family="' + MONO + '" fill="#596674">' + t + '</text>';
    });
    s += '<text x="' + (padL + w / 2) + '" y="246" text-anchor="middle" font-size="11" fill="#4A5561">할당 코어 수 (N)</text>';
    s += '<line x1="' + padL + '" y1="' + asymY + '" x2="' + (520 - padR) + '" y2="' + asymY + '" stroke="#8A96A3" stroke-width="1.5" stroke-dasharray="5 4"/>';
    s += '<text x="' + (520 - padR - 4) + '" y="' + (asymY - 6) + '" text-anchor="end" font-size="11" font-weight="600" fill="#4A5561">이론 상한 ' + maxSpeedup.toFixed(1) + '×</text>';
    s += '<polyline fill="none" stroke="#003675" stroke-width="3" points="' + pts.join(' ') + '"/>';
    s += '<line x1="' + curX + '" y1="' + (padT + h) + '" x2="' + curX + '" y2="' + curY + '" stroke="#1D4ED8" stroke-width="1.5" stroke-dasharray="3 3"/>';
    s += '<circle cx="' + curX + '" cy="' + curY + '" r="6" fill="#1D4ED8" stroke="#FFFFFF" stroke-width="2"/>';
    s += '<text x="' + (curX > 370 ? curX - 10 : curX + 10) + '" y="' + (curY - 8) + '" text-anchor="' + (curX > 370 ? 'end' : 'start') + '" font-size="12" font-weight="700" font-family="' + MONO + '" fill="#1E40AF">' + speedup.toFixed(2) + '× (N=' + N + ')</text>';
    document.getElementById('amdahl-svg').innerHTML = s;
  }
  if (sliderP && sliderN && document.getElementById('amdahl-svg')) {
    sliderP.addEventListener('input', renderAmdahl);
    sliderN.addEventListener('input', renderAmdahl);
    renderAmdahl();
  }

  // 2·3장: 명령 복사(클립보드가 없으면 예전 방식으로)
  function announce(text) {
    if (!live) return;
    live.textContent = '';
    setTimeout(function () { live.textContent = text; }, 30);
  }
  function copyText(text, btn) {
    var markDone = function () {
      if (btn.getAttribute('data-orig') === null) btn.setAttribute('data-orig', btn.textContent);
      var orig = btn.getAttribute('data-orig');
      btn.textContent = '복사됨';
      btn.classList.add('is-copied');
      announce('복사됨');
      clearTimeout(btn._edu);
      btn._edu = setTimeout(function () {
        btn.textContent = orig;
        btn.classList.remove('is-copied');
      }, 1400);
    };
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(markDone).catch(function () { fallbackCopy(text, markDone); });
    } else {
      fallbackCopy(text, markDone);
    }
  }
  function fallbackCopy(text, cb) {
    var ta = document.createElement('textarea');
    ta.value = text;
    ta.setAttribute('readonly', '');
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    try { document.execCommand('copy'); } catch (e) {}
    document.body.removeChild(ta);
    cb();
  }
  Array.prototype.forEach.call(root.querySelectorAll('.copy-btn'), function (btn) {
    btn.addEventListener('click', function () { copyText(btn.getAttribute('data-copy') || '', btn); });
  });
})();
