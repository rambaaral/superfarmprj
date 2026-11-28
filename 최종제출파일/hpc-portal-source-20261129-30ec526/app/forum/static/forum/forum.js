/* 이용자 포럼의 작은 동작: 삭제 전에 한 번 묻는다. 스크립트가 꺼져 있어도 삭제는 된다(묻지 않을 뿐이다). */
(function () {
  document.querySelectorAll('form[data-forum-confirm]').forEach(function (form) {
    form.addEventListener('submit', function (event) {
      if (!window.confirm(form.getAttribute('data-forum-confirm'))) event.preventDefault();
    });
  });
})();
