(function(){
 'use strict';
 document.querySelectorAll('.hpc-training pre > code').forEach((code,index)=>{
   const button=document.createElement('button');button.type='button';button.className='hpc-training-copy';button.textContent='명령 복사';button.setAttribute('aria-label','명령 복사 '+(index+1));
   const status=document.createElement('span');status.setAttribute('role','status');
   button.addEventListener('click',async()=>{try{await navigator.clipboard.writeText(code.textContent);status.textContent=' 명령만 복사했습니다.';}catch(e){status.textContent=' 복사 기능을 쓸 수 없습니다. 명령을 직접 선택해 복사하세요.';}});
   code.parentElement.before(button,status);
 });
 // 3×3 갤러리 해설(점진적 향상): JS가 없으면 <details> 안 줄별 설명을 그대로 읽는다. JS가 있으면 같은 내용을 해설 창으로 연다.
 const H=window.HPCTraining;if(!H||!H.ExplainPane)return;
 const blocks=[...document.querySelectorAll('.hpc-explain-static[data-hpc-explain]')];if(!blocks.length)return;
 const pane=new H.ExplainPane({});
 (blocks[0].closest('.hpc-gallery')||blocks[0].parentElement).after(pane.host);
 const text=(li,sel)=>li.querySelector(sel)?.textContent.trim()||'';
 for(const d of blocks){
   const model={id:d.dataset.hpcExplain,title:d.dataset.title,lines:[...d.querySelectorAll('li[data-line]')].map(li=>({n:Number(li.dataset.line),code:li.querySelector('code')?.textContent||'',entry:li.querySelector('[data-role]')?{role:text(li,'[data-role]'),syntax:text(li,'[data-syntax]'),why:text(li,'[data-why]')}:null}))};
   const b=document.createElement('button');b.type='button';b.className='hpc-explain-open';b.textContent=d.querySelector('summary').textContent;b.dataset.hpcExplainOpen=model.id;
   b.addEventListener('click',()=>pane.open(model,b));
   d.hidden=true;d.after(b);
 }
})();
