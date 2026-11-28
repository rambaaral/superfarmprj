/* mu-plugin hpc-usability.php 가 바닥에 넣던 스크립트(운영 홈 HTML 2026-11-23). 바꾼 곳: 이용신청 주소를 사이트 상대 주소로. */
document.querySelectorAll('form').forEach(form=>{
 const op=form.querySelector('input[name="op"]');
 if(op?.value!=='reopen')return;
 const id=form.querySelector('input[name="id"]')?.value;if(!id)return;
 const url=new URL("/application/?view=apply",location.origin);url.searchParams.set('id',id);
 const link=document.createElement('a');link.className='button';link.href=url.href;link.textContent='신청 수정 시작';form.replaceWith(link);
});
document.querySelectorAll('.table-scroll').forEach(el=>{if(!el.previousElementSibling?.classList.contains('hpc-scroll-hint')){const p=document.createElement('p');p.className='hpc-scroll-hint';p.textContent='표를 좌우로 밀어 전체 내용을 확인하세요.';el.before(p);}});
document.querySelectorAll('.hpc-board-button-print').forEach(el=>{el.textContent='인쇄';el.setAttribute('aria-label','게시글 인쇄');});
document.querySelectorAll('input[type=radio][name=account_type]').forEach((el,i)=>{el.id='hpc-account-type-'+i;const label=el.closest('label');if(label)label.htmlFor=el.id;});
