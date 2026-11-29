/* 담당자 메일함 목록의 「전체 선택」과 고른 수 표시(결정 P027). 스크립트가 없어도 하나씩 골라 처리할 수 있다.
   인라인 스크립트·eval 없이 같은 사이트 파일로만 동작한다(관리 화면 CSP). */
(function () {
  'use strict';
  document.querySelectorAll('[data-hpc-mail-bulk]').forEach(function (form) {
    var all = form.querySelector('[data-hpc-mail-all]');
    var picked = form.querySelector('[data-hpc-mail-picked]');
    var boxes = Array.prototype.slice.call(form.querySelectorAll('input[name="ids"]'));
    var buttons = Array.prototype.slice.call(form.querySelectorAll('button[name="op"]'));
    if (!boxes.length) { buttons.forEach(function (b) { b.disabled = true; }); return; }
    function update() {
      var n = boxes.filter(function (b) { return b.checked; }).length;
      buttons.forEach(function (b) { b.disabled = n === 0; });
      if (picked) { picked.textContent = n ? n + '통 고름' : ''; }
      if (all) { all.checked = n === boxes.length; all.indeterminate = n > 0 && n < boxes.length; }
    }
    if (all) {
      all.hidden = false;
      all.addEventListener('change', function () { boxes.forEach(function (b) { b.checked = all.checked; }); update(); });
    }
    boxes.forEach(function (b) { b.addEventListener('change', update); });
    update();
  });
}());
