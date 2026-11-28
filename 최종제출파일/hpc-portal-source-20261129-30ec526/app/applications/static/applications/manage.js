/* 이용신청 운영 화면(/manage/hpc/…)의 작은 동작. 인라인 스크립트였던 것을 파일로 옮겼다(CSP, 2026-11-25). */
(function () {
  // 일괄 메일: 전체 선택·전체 해제
  document.querySelectorAll("[data-bulk-check]").forEach(function (b) {
    b.addEventListener("click", function () {
      var on = b.getAttribute("data-bulk-check") === "1";
      document.querySelectorAll("#hpc-bulk-compose input[name='ids[]']:not(:disabled)").forEach(function (c) { c.checked = on; });
    });
  });
  // 일괄 메일 보내기 확인: 두 번 누르지 못하게 단추를 끈다
  var f = document.getElementById("hpc-bulk-confirm");
  if (f) f.addEventListener("submit", function () {
    var b = f.querySelector("[type=submit]");
    setTimeout(function () { b.disabled = true; }, 0);
  });
})();
