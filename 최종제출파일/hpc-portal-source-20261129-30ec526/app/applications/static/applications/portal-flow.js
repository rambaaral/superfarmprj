/* portal.php가 회원 페이지(이용신청·신청현황) 바닥에 넣던 스크립트. 바꾼 곳 두 군데: 로그인 이유 안내는 서버가 그려서 뺐고(M2), 공문 칸과 그 검사는 없앴다(P030). */
(function(){
 // GUI 개선 8: 표 머리 글을 각 칸의 이름표로 붙이고 「좌우로 밀어」 안내는 좁은 화면에서 숨긴다.
 document.querySelectorAll('.portal-service .table-scroll').forEach(box=>{const table=box.querySelector('table');if(!table)return;const heads=[...table.querySelectorAll('thead th')].map(th=>th.textContent.trim());if(!heads.length)return;
  table.querySelectorAll('tbody tr').forEach(tr=>[...tr.children].forEach((td,i)=>{if(heads[i]&&!td.hasAttribute('colspan'))td.dataset.label=heads[i];}));box.classList.add('hpc-cards');
  (box.closest('.portal-service')||document).querySelectorAll('p,small,span,div').forEach(e=>{if(!e.contains(box)&&e.textContent.trim().length<60&&/좌우로 밀어/.test(e.textContent)&&!e.querySelector('p,div'))e.classList.add('hpc-cards-hint');});});
 // GUI 개선 11: 신청서의 필수 항목 표시(*)와 안내.
 const save=document.querySelector('.portal-service form [name="op"][value="save"]')?.closest('form');
 if(save){
  const mark=el=>{if(!el||el.querySelector('.hpc-required'))return;const s=document.createElement('span');s.className='hpc-required';s.setAttribute('aria-hidden','true');s.textContent='*';el.appendChild(s);};
  save.querySelectorAll('input[required],select[required],textarea[required]').forEach(f=>{if(f.type==='checkbox'||f.type==='radio'){const fs=f.closest('fieldset');if(fs&&f.type==='radio')mark(fs.querySelector('legend'));return;}if(/^phone_[23]$/.test(f.name))return;mark(save.querySelector('label[for="'+f.id+'"]'));});
  const dom=save.querySelector('input[name="domains[]"]')?.closest('fieldset');if(dom){mark(dom.querySelector('legend'));const h=document.createElement('p');h.id='hpc-domains-help';h.textContent='하나 이상 선택해 주세요.';dom.querySelector('legend').insertAdjacentElement('afterend',h);}
  const note=document.createElement('p');note.className='hpc-required-note';note.innerHTML='<span class="hpc-required" aria-hidden="true">*</span> 표시는 꼭 입력할 항목입니다. 필수 항목을 모두 채워야 저장됩니다.';save.prepend(note);
  ['account1','account2'].forEach(n=>{const f=save.querySelector('[name="'+n+'"]');if(f){f.pattern='[a-z0-9_]{5,32}';f.maxLength=32;f.setAttribute('autocapitalize','off');f.spellcheck=false;}});
  // P6 Q09: 100노드를 넘으면 초과 사유를 필수로(서버도 같은 검사).
  const nodes=save.querySelector('[name="nodes"]'),over=save.querySelector('[name="nodes_over_reason"]');
  if(nodes&&over){const box=over.closest('.hpc-over-reason');const sync=()=>{const need=Number(nodes.value)>100;over.required=need;if(box)box.hidden=!need&&!over.value.trim();};nodes.addEventListener('input',sync);sync();}
  // 떠나기 전 확인: 바꾼 내용이 있고 아직 저장하지 않았을 때만.
  let dirty=false;save.addEventListener('input',()=>{dirty=true;});save.addEventListener('change',()=>{dirty=true;});
  window.addEventListener('beforeunload',e=>{if(dirty&&!save.dataset.busy){e.preventDefault();e.returnValue='';}});
  save.hpcClean=()=>{dirty=false;};
 }
})();
document.querySelectorAll('.portal-service form').forEach(form=>{
 const op=form.querySelector('[name="op"]');
 if(!op||!['save','submit','reopen','cancel_amend','transition','withdraw','delete','staff','correction_request','correction_decide'].includes(op.value))return;
 form.noValidate=true;
 if(op.value==='transition'){
 const next=form.querySelector('[name="next"]'),note=form.querySelector('[name="note"]'),reason=form.querySelector('[name="reason"]'),box=form.querySelector('.hpc-reason-field');
 const help=document.createElement('p');help.id='hpc-note-help';help.textContent='보완 요청·미선정은 처리 사유를 꼭 고르고, 「기타」를 고르면 메시지를 꼭 적어 주세요. 그 외 단계는 메시지만 선택으로 적습니다.';note.insertAdjacentElement('afterend',help);
 // A3 Q05: 고른 단계의 사유 묶음만 보여주고, 보완 요청·미선정이 아니면 사유 칸을 숨긴다(서버에서도 다시 확인).
 const sync=()=>{
  const need=['needs_revision','rejected'].includes(next.value);
  if(reason){
   reason.querySelectorAll('optgroup').forEach(g=>{const on=g.dataset.state===next.value;g.hidden=!on;g.disabled=!on;});
   const sel=reason.selectedOptions[0];if(sel&&sel.parentElement.tagName==='OPTGROUP'&&sel.parentElement.disabled)reason.value='';
   reason.required=need;reason.disabled=!need;if(box)box.hidden=!need;
  }
  note.required=reason?need&&reason.value==='기타':need;
  // P7: 보완 요청일 때만 기한·돌아갈 단계 칸
  const rev=form.querySelector('.hpc-revision-fields');if(rev)rev.hidden=next.value!=='needs_revision';
 };
 next.addEventListener('change',sync);if(reason)reason.addEventListener('change',sync);sync();
 }

 function fieldError(field,message){
  field.setAttribute('aria-invalid','true');
  let error=document.createElement('p');error.className='flow-field-error';error.style.color='#a62424';error.textContent=message;
  error.id='flow-error-'+Math.random().toString(36).slice(2);
  field.dataset.flowOldDescription=field.getAttribute('aria-describedby')||'';
  field.setAttribute('aria-describedby',(field.dataset.flowOldDescription+' '+error.id).trim());
  field.insertAdjacentElement('afterend',error);
 }
 form.addEventListener('submit',async event=>{
  event.preventDefault();
  if(form.dataset.busy)return;
  form.querySelectorAll('.flow-field-error').forEach(e=>e.remove());
  form.querySelectorAll('[aria-invalid="true"]').forEach(e=>{e.removeAttribute('aria-invalid');if('flowOldDescription' in e.dataset){if(e.dataset.flowOldDescription)e.setAttribute('aria-describedby',e.dataset.flowOldDescription);else e.removeAttribute('aria-describedby');delete e.dataset.flowOldDescription;}});
  let first=null;
  Array.from(form.elements).forEach(field=>{
   if(!field.willValidate || field.validity.valid)return;
   const message=field.name==='usage_rules'?'이용 수칙에 동의해 주세요.':field.name==='next'?'다음 단계를 선택해 주세요.':field.name==='reason'?'처리 사유를 골라 주세요.':field.name==='note'&&field.validity.valueMissing?'처리 사유가 「기타」이면 메시지를 적어 주세요.':/^account[12]$|^issued_account$/.test(field.name)&&(field.validity.patternMismatch||field.validity.tooLong)?'계정명은 영문 소문자·숫자·밑줄(_)만 써서 5자 이상으로 입력해 주세요.':field.name==='decision'?'승인 또는 반려를 골라 주세요.':/^correction_/.test(field.name)&&field.validity.valueMissing?'사유를 적어 주세요.':field.name==='nodes_over_reason'&&field.validity.valueMissing?'100노드를 넘게 요청하면 초과 사유를 적어 주세요.':['nodes','disk'].includes(field.name)&&field.validity.rangeUnderflow?'1 이상의 정수로 적어 주세요.':field.type==='checkbox'?'필수 확인 항목에 체크해 주세요.':field.type==='file'?'필수 첨부파일을 선택해 주세요.':field.validity.valueMissing?'필수 항목을 입력해 주세요.':'입력 형식과 허용 범위를 확인해 주세요.';
   fieldError(field,message);if(!first)first=field;
  });
  if(op.value==='save'){ // GUI 개선 11: 저장 전에 업무분야·계정명 중복을 바로 알린다(서버 검증은 그대로)
   const dom=form.querySelector('input[name="domains[]"]');if(dom&&!form.querySelector('input[name="domains[]"]:checked')){fieldError(dom.closest('fieldset').querySelector('legend'),'업무분야를 하나 이상 선택해 주세요.');if(!first)first=dom;}
   const a1=form.querySelector('[name="account1"]'),a2=form.querySelector('[name="account2"]');if(a1&&a2&&a1.value&&a1.value===a2.value){fieldError(a2,'희망 계정명 2안은 1안과 다르게 입력해 주세요.');if(!first)first=a2;}
  }
  if(op.value==='submit'){
   form.querySelectorAll('input[type=file][data-max-bytes]').forEach(f=>{const max=Number(f.dataset.maxBytes);if(max&&f.files.length&&f.files[0].size>max){fieldError(f,'파일당 '+Math.round(max/1048576)+'MB 이하로 올려 주세요(사이트 업로드 설정값).');if(!first)first=f;}}); // P6 Q13
  }
  if(first){first.focus();first.scrollIntoView({block:'center'});return;}
  // GUI 개선 10·15: 결과 확정과 수정 취소는 한 번 더 묻는다.
  if(op.value==='transition'){const n=form.querySelector('[name="next"]');const label=n.options[n.selectedIndex]?.text||'';if(['selected','rejected'].includes(n.value)&&!confirm('「'+label+'」(으)로 확정하면 신청인에게 결과 알림 메일이 갑니다. 진행할까요?'))return;}
  if(op.value==='cancel_amend'&&!confirm('저장한 수정 내용을 버리고 이전 제출본으로 되돌릴까요?'))return;
  if(op.value==='withdraw'&&!confirm('신청을 철회할까요? 철회하면 되돌릴 수 없습니다.'))return;
  if(op.value==='delete'&&!confirm('작성 중인 신청을 삭제할까요? 작성 내용과 올린 파일이 모두 지워지고 되돌릴 수 없습니다.'))return;

  const data=new FormData(form);data.set('hpc_flow_ajax','1');
  let alert=form.querySelector('.flow-error');
  if(!alert){alert=document.createElement('p');alert.className='flow-error error';alert.setAttribute('role','alert');form.prepend(alert);}
  alert.textContent='처리 중입니다. 잠시만 기다려 주세요.';alert.setAttribute('role','status');form.dataset.busy='1';
  const buttons=Array.from(form.querySelectorAll('button[type=submit],button:not([type])'));buttons.forEach(b=>b.disabled=true);
  try{
   const response=await fetch(form.action||location.href,{method:'POST',body:data,credentials:'same-origin',headers:{Accept:'application/json'}});
   const result=await response.json();
   if(!result.success){ // P7 D10: 같은 회차·과제·사용 구분의 본인 신청이 있으면 확인란과 이어쓰기 링크를 보인다
    const dup=form.querySelector('.hpc-dup-confirm');if(result.data?.duplicate&&dup){dup.hidden=false;const l=dup.querySelector('.hpc-dup-continue');if(l&&result.data.continue){l.href=result.data.continue;l.hidden=false;}}
    throw new Error(result.data?.message||'입력 내용을 확인해 주세요.');}
   if(form.hpcClean)form.hpcClean();location.assign(result.data.redirect);
  }catch(error){alert.setAttribute('role','alert');alert.textContent=error instanceof SyntaxError?'응답을 확인할 수 없습니다. 입력은 유지되었습니다. 신청현황에서 처리 여부를 확인해 주세요.':error.message;alert.scrollIntoView({block:'center'});delete form.dataset.busy;buttons.forEach(b=>b.disabled=false);}
 });
});
if(new URL(location.href).searchParams.has('saved')){const u=new URL(location.href);u.searchParams.delete('saved');u.searchParams.delete('result');history.replaceState(null,'',u);}
