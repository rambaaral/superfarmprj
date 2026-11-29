/* Q&A 화면의 작은 동작(M6). KBoard 스크립트(jQuery)가 하던 일 가운데 쓰는 것만: 정렬 바꾸면 다시 불러오기, 인쇄, 삭제 확인. */
(function () {
  document.querySelectorAll('[data-qna-sort]').forEach(function (select) {
    select.addEventListener('change', function () { select.form.submit(); });
  });
  document.querySelectorAll('[data-qna-print]').forEach(function (button) {
    button.addEventListener('click', function () { window.print(); });
  });
  document.querySelectorAll('form[data-qna-delete]').forEach(function (form) {
    form.addEventListener('submit', function (event) {
      if (!window.confirm('삭제하시겠습니까?')) event.preventDefault();
    });
  });
})();
