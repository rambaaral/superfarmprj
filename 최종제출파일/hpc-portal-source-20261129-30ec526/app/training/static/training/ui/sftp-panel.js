(function(H){
'use strict';
// SFTP 사이드바(파일 전송 창). 상태는 이 객체가 가진다: path(SFTP 현재 폴더)·follow(터미널 폴더 따라가기, 기본 꺼짐)·hidden(숨김 파일)·selected·monitor(원격 모니터링)·received(받은 파일).
// 올리기는 내 PC 쪽 예제 파일을 SFTP 현재 폴더로(실제 PC 파일은 읽지 않음). 내려받기는 '받은 파일' 목록에 추가하고, 거기서 이 컴퓨터로 저장할 수 있다.
// 끌어 놓기에는 키보드·터치 대안 버튼(올리기·내려받기)이 있다.
const n=(tag,text,attrs={})=>{const x=document.createElement(tag);if(text!==null&&text!==undefined)x.textContent=text;for(const [k,v] of Object.entries(attrs))x.setAttribute(k,String(v));return x;};
const b=(text,fn,attrs={})=>{const x=n('button',text,{type:'button',...attrs});x.addEventListener('click',fn);return x;};
// 아이콘 + 짧은 글자 단추(D6). 아이콘은 그릴 때 H.uiIcon으로 만든다(session-dialog.js).
const ib=(icon,text,fn,attrs={})=>{const x=b(text,fn,attrs);x.prepend(H.uiIcon(icon));return x;};
const size=v=>v>=1073741824?(v/1073741824).toFixed(1)+'G':v>=1048576?(v/1048576).toFixed(1)+'M':v>=1024?(v/1024).toFixed(1)+'K':String(v);
class SftpPanel {
 constructor(engine,options){this.engine=engine;this.options=options;this.path=engine.e.home;this.follow=false;this.hidden=false;this.selected=null;this.monitor=false;this.received=[];this.form=null;}
 reset(){this.path=this.engine.e.home;this.selected=null;this.received=[];this.form=null;}
 changed(){this.options.onChange();}
 // 폴더 이동 뒤 포커스: 새 목록의 첫 행(경로 입력줄에서 이동했으면 입력줄 그대로).
 go(path){const fromBar=document.activeElement?.id==='hpc-sftp-path';try{const p=this.engine.path(path);this.engine.sftpList(p);this.path=p;this.selected=null;this.form=null;}catch(e){this.options.notice(e.message);}this.changed();this.focus(fromBar?'#hpc-sftp-path':'.hpc-sftp tbody [data-hpc-sftp]');}
 // 다시 그리기는 동기(changed → render)이므로 바로 포커스를 둔다(다음 프레임에 옮기면 그 사이 입력을 빼앗는다).
 focus(selector){document.querySelector(selector)?.focus({preventScroll:true});}
 upload(name){const msg=this.engine.upload(this.path,name);this.options.notice(msg);this.form=null;this.changed();}
 download(path){const target=path||this.selected;if(!target){this.options.notice('내려받을 파일을 목록에서 고르세요.');return;}
  let st;try{st=this.engine.stat(target);}catch(e){this.options.notice(e.message);return;}
  if(st.type==='dir'){this.options.notice('폴더는 내려받지 않습니다. 파일을 고르세요.');return;}
  this.engine.download(target);const meta=this.engine.meta[st.path]||{};
  this.received=[{name:st.name,path:st.path,kind:meta.kind||'text',asset:meta.asset||null,url:meta.url||null,text:meta.kind?null:this.engine.files[st.path]},...this.received.filter(x=>x.path!==st.path)].slice(0,8);
  this.options.notice(st.name+' 내려받음 → 받은 파일');this.changed();}
 remove(){const target=this.selected;if(!target){this.options.notice('지울 파일·폴더를 목록에서 고르세요.');return;}H.ask(this.engine.dirs.has(this.engine.path(target))?target+' 폴더를 지울까요? 안의 파일과 폴더도 모두 지워집니다. 되돌릴 수 없습니다.':target+' 을(를) 지울까요? 되돌릴 수 없습니다.').then(ok=>{if(!ok)return;try{this.engine.sftpDelete(target);this.selected=null;this.options.notice('지웠습니다: '+target);}catch(e){this.options.notice(e.message);}this.changed();});}
 // 고르기는 다시 그리지 않고 표시만 바꾼다(두 번 누르기 사이에 목록이 바뀌거나 스크롤이 돌아가지 않게).
 select(path,table){this.selected=path;table.querySelectorAll('[data-hpc-sftp]').forEach(x=>{const on=x.dataset.hpcSftp===path;x.setAttribute('aria-pressed',String(on));x.closest('tr').classList.toggle('is-selected',on);});}
 open(entry){if(entry.type==='dir'){this.go(entry.path);return;}this.view(entry);}
 // 읽기 전용 보기 창. 그림은 그림으로, 글자는 그대로. 스크립트면 「해설」.
 view(entry){const e=this.engine,meta=e.meta[entry.path]||{};
  H.modal(entry.name+' (읽기 전용)',(d,close)=>{
   if(meta.kind==='png'&&meta.url){d.append(n('img',null,{src:meta.url,alt:entry.name+' — 진짜 실행으로 만든 그림',class:'hpc-sftp-image'}));} // T026
   else if(meta.kind==='png'&&this.options.assetsUrl){d.append(n('img',null,{src:this.options.assetsUrl+meta.asset,alt:entry.name+' — iris 꽃잎 길이·너비 산점도(예시 결과)',class:'hpc-sftp-image'}));}
   else if(meta.kind)d.append(n('p','그림·실행 파일은 글자로 볼 수 없습니다.'));
   else d.append(n('pre',e.files[entry.path]||'(빈 파일)',{class:'hpc-sftp-view',tabindex:'0','aria-label':entry.name+' 내용'}));
   const opener=this.options.explainFor?.(entry.path);
   if(opener)d.append(b('해설',()=>{close();opener(document.querySelector('[data-hpc-sftp="'+CSS.escape(entry.path)+'"]'));},{'data-hpc-sftp-explain':entry.path}));
   d.append(b('닫기',close));
  },document.activeElement);}
 render(parent,shell){
  const e=this.engine,root=n('div',null,{class:'hpc-sftp'});parent.append(root);
  if(this.follow&&shell)this.path=shell.cwd;
  let list;try{list=e.sftpList(this.path,{hidden:this.hidden});}catch(err){this.path=e.e.home;list=e.sftpList(this.path,{hidden:this.hidden});}
  // 경로 입력줄
  const pathForm=n('form',null,{class:'hpc-sftp-pathbar'}),input=n('input',null,{id:'hpc-sftp-path','data-hpc-sftp-path':'true',autocomplete:'off',spellcheck:'false'});input.value=this.path;
  pathForm.append(n('label','경로',{for:'hpc-sftp-path'}),input);pathForm.addEventListener('submit',ev=>{ev.preventDefault();this.go(input.value);});root.append(pathForm);
  // 작은 버튼 줄
  const tools=n('div',null,{class:'hpc-sftp-tools',role:'group','aria-label':'SFTP 도구'});
  tools.append(ib('up','위로',()=>this.go(this.path==='/'?'/':this.path.slice(0,this.path.lastIndexOf('/'))||'/'),{'data-hpc-sftp-tool':'up'}),ib('refresh','새로고침',()=>{this.changed();this.focus('[data-hpc-sftp-tool="refresh"]');},{'data-hpc-sftp-tool':'refresh'}),
   ib('mkdir','새 폴더',()=>{this.form=this.form==='mkdir'?null:'mkdir';this.changed();this.focus('#hpc-sftp-new');},{'data-hpc-sftp-tool':'mkdir','aria-expanded':String(this.form==='mkdir')}),
   ib('upload','올리기',()=>{this.form=this.form==='upload'?null:'upload';this.changed();this.focus('[data-hpc-sftp-upload]');},{'data-hpc-sftp-tool':'upload','aria-expanded':String(this.form==='upload')}),
   ib('download','내려받기',()=>this.download(),{'data-hpc-sftp-tool':'download'}),ib('delete','삭제',()=>this.remove(),{'data-hpc-sftp-tool':'delete'}),
   ib('eye','숨김 파일',()=>{this.hidden=!this.hidden;this.changed();this.focus('[data-hpc-sftp-tool="hidden"]');},{'data-hpc-sftp-tool':'hidden','aria-pressed':String(this.hidden)}));
  root.append(tools);
  if(this.form==='mkdir'){const f=n('form',null,{class:'hpc-sftp-form'}),x=n('input',null,{id:'hpc-sftp-new',autocomplete:'off'});f.append(n('label','새 폴더 이름',{for:'hpc-sftp-new'}),x,n('button','만들기',{type:'submit'}));f.addEventListener('submit',ev=>{ev.preventDefault();try{e.sftpMkdir(this.path,x.value.trim());this.form=null;this.options.notice('폴더를 만들었습니다: '+x.value.trim());}catch(err){this.options.notice(err.message);}this.changed();});root.append(f);}
  if(this.form==='upload'){const f=n('div',null,{class:'hpc-sftp-form',role:'group','aria-label':'올릴 예제 파일 (내 PC 쪽)'});e.pcFiles().forEach(name=>f.append(b(name,()=>this.upload(name),{'data-hpc-sftp-upload':name})));root.append(f);}
  // 목록 표(이름·크기·수정·권한), 폴더 먼저. 행 버튼: 누르기=고르기, 두 번 누르기·Enter=열기.
  const wrap=n('div',null,{class:'hpc-sftp-table'}),table=n('table'),caption=n('caption','SFTP 목록 · '+this.path),head=n('tr');
  ['이름','크기','수정','권한'].forEach(t=>head.append(n('th',t,{scope:'col'})));const thead=n('thead'),tbody=n('tbody');thead.append(head);
  if(this.path!=='/'){const tr=n('tr'),td=n('td');const up=b('..',()=>{},{'data-hpc-sftp':'..','data-hpc-sftp-type':'up','aria-label':'상위 폴더'});up.prepend(H.uiIcon('up'));up.addEventListener('dblclick',()=>tools.firstChild.click());up.addEventListener('keydown',ev=>{if(ev.key==='Enter'){ev.preventDefault();tools.firstChild.click();}});td.append(up);tr.append(td,n('td',''),n('td',''),n('td',''));tr.addEventListener('dblclick',ev=>{if(ev.target.closest('button'))return;tools.firstChild.click();});tbody.append(tr);}
  for(const entry of list){
   const tr=n('tr'),td=n('td'),pick=b(entry.name,()=>this.select(entry.path,table),{'data-hpc-sftp':entry.path,'data-hpc-sftp-type':entry.type==='dir'?'dir':'file','aria-pressed':String(this.selected===entry.path),'aria-label':(entry.type==='dir'?'폴더 ':'파일 ')+entry.name});
   // 폴더 표시: 폴더 아이콘(장식) + 화면에 안 보이는 ▸(목록 글자에서 폴더를 구분하는 기존 표시, ui-040 시험 47행).
   if(entry.type==='dir'){const mark=n('span','▸ ',{class:'hpc-training-sr','aria-hidden':'true'});pick.prepend(H.uiIcon('folder'),mark);}else pick.prepend(H.uiIcon('file'));
   pick.addEventListener('dblclick',()=>this.open(entry));pick.addEventListener('keydown',ev=>{if(ev.key==='Enter'){ev.preventDefault();this.open(entry);}});
   pick.draggable=true;pick.addEventListener('dragstart',ev=>{ev.dataTransfer.setData('application/x-hpc-sftp',entry.path);ev.dataTransfer.setData('text/plain',entry.name);});
   // 행 전체가 대상: 칸을 누르면 고르기, 두 번 누르면 열기. 단추에서 올라온 사건은 단추가 이미 처리했으므로 무시한다(재귀·창 두 번 열림 방지).
   tr.addEventListener('click',ev=>{if(ev.target.closest('button'))return;pick.click();});tr.addEventListener('dblclick',ev=>{if(ev.target.closest('button'))return;this.open(entry);});
   td.append(pick);tr.append(td,n('td',entry.type==='dir'?'':size(entry.size)),n('td',entry.mtime),n('td',entry.perms));if(this.selected===entry.path)tr.className='is-selected';tbody.append(tr);}
  table.append(caption,thead,tbody);wrap.append(table);root.append(wrap);wrap.addEventListener('scroll',()=>{this.scroll=[this.path,wrap.scrollTop];});if(this.scroll&&this.scroll[0]===this.path)requestAnimationFrame(()=>{wrap.scrollTop=this.scroll[1];});
  wrap.addEventListener('dragover',ev=>{if([...ev.dataTransfer.types].includes('application/x-hpc-pc')){ev.preventDefault();wrap.classList.add('is-drop');}});
  wrap.addEventListener('dragleave',()=>wrap.classList.remove('is-drop'));
  wrap.addEventListener('drop',ev=>{const name=ev.dataTransfer.getData('application/x-hpc-pc');wrap.classList.remove('is-drop');if(name){ev.preventDefault();this.upload(name);}});
  // 내 PC 쪽(연습용 예제·받은 파일). 끌어서 SFTP 목록에 놓으면 올리기, SFTP 파일을 여기에 놓으면 내려받기.
  // 내 PC 칸(아래 고정): 예제 파일 · 받은 파일.
  const pc=n('section',null,{class:'hpc-sftp-pc','aria-labelledby':'hpc-sftp-pc-title'});pc.append(n('h4','내 PC (예제 파일, 연습용)',{id:'hpc-sftp-pc-title'}));
  const files=n('ul');e.pcFiles().forEach(name=>{const li=n('li'),item=n('span',name,{draggable:'true',class:'hpc-sftp-pcfile'});item.addEventListener('dragstart',ev=>ev.dataTransfer.setData('application/x-hpc-pc',name));item.prepend(H.uiIcon('file'));li.append(item,ib('upload','올리기',()=>this.upload(name),{'aria-label':name+' 올리기','data-hpc-pc-upload':name}));files.append(li);});pc.append(files);
  pc.append(n('h4','받은 파일',{id:'hpc-sftp-received-title'}));
  if(this.received.length){const got=n('ul',null,{'aria-labelledby':'hpc-sftp-received-title'});this.received.forEach(x=>{const li=n('li');li.append(n('span',x.name+' ',{class:'hpc-sftp-got'}));li.append(ib('download','이 컴퓨터에 저장',()=>this.options.save(x),{'aria-label':x.name+' 이 컴퓨터에 저장','data-hpc-save':x.name}));got.append(li);});pc.append(got);}
  pc.addEventListener('dragover',ev=>{if([...ev.dataTransfer.types].includes('application/x-hpc-sftp')){ev.preventDefault();pc.classList.add('is-drop');}});
  pc.addEventListener('dragleave',()=>pc.classList.remove('is-drop'));
  pc.addEventListener('drop',ev=>{const path=ev.dataTransfer.getData('application/x-hpc-sftp');pc.classList.remove('is-drop');if(path){ev.preventDefault();this.download(path);}});
  root.append(pc);
  // 아래 확인란 두 개
  const opts=n('div',null,{class:'hpc-sftp-options'});
  [['follow','터미널 폴더 따라가기'],['monitor','원격 모니터링']].forEach(([key,label])=>{const x=n('input',null,{type:'checkbox',id:'hpc-sftp-'+key});x.checked=this[key];x.addEventListener('change',()=>{this[key]=x.checked;this.changed();this.focus('#hpc-sftp-'+key);});const l=n('label',label,{for:x.id});opts.append(n('span'));opts.lastChild.append(x,l);});
  root.append(opts);
 }
}
H.SftpPanel=SftpPanel;
})(window.HPCTraining);
