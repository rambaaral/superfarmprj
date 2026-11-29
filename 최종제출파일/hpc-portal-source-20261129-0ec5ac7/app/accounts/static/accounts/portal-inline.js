/* portal.php가 회원 페이지 바닥에 넣던 스크립트 가운데 신청 목록 표 부분(GUI 개선 8). 로그인 이유 안내(GUI 개선 13)는 서버가 그리고, 신청서 부분(GUI 개선 11)은 M3에서 옮긴다. */
(function(){
 // GUI 개선 8: 표 머리 글을 각 칸의 이름표로 붙이고 「좌우로 밀어」 안내는 좁은 화면에서 숨긴다.
 document.querySelectorAll('.portal-service .table-scroll').forEach(box=>{const table=box.querySelector('table');if(!table)return;const heads=[...table.querySelectorAll('thead th')].map(th=>th.textContent.trim());if(!heads.length)return;
  table.querySelectorAll('tbody tr').forEach(tr=>[...tr.children].forEach((td,i)=>{if(heads[i]&&!td.hasAttribute('colspan'))td.dataset.label=heads[i];}));box.classList.add('hpc-cards');
  (box.closest('.portal-service')||document).querySelectorAll('p,small,span,div').forEach(e=>{if(!e.contains(box)&&e.textContent.trim().length<60&&/좌우로 밀어/.test(e.textContent)&&!e.querySelector('p,div'))e.classList.add('hpc-cards-hint');});});
})();
