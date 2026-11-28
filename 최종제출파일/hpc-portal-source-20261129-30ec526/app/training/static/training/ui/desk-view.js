(function(H){
'use strict';
// T020(D012·D013) 사용 모의 「전체 화면」(0.14.1에 「크게 보기」에서 이름 바꿈): 페이지 위를 덮는 레이어 + 지원되는 브라우저에서는 그 레이어에 전체 화면.
// 0.14.1: 브라우저 전체 화면에 들어갔다가 빠지면(Esc 등) 레이어도 함께 닫는다. 새로고침으로 다시 열린 레이어(전체 화면 아님)에는 작업 표시줄에 「전체 화면」 단추가 보인다.
// 열림 여부는 history.state.hpcDesk에만 둔다(저장소 없음, 같은 탭 새로고침에 유지, 뒤로 가기 = 닫기).
// 레이어 root와 두 자식(desktop·taskbar)은 한 번 만들고 다시 쓴다. 다시 그릴 때 root를 떼면 전체 화면이 풀리기 때문.
// 창: 고정 배치(끌기 없음). 넓음(≥1024) 3창 나란히, 중간(640~1023) SSH 위·나머지 아래 2칸, 좁음(<640) 한 번에 한 창(작업 표시줄로 전환).
const n=(tag,text,attrs={})=>{const x=document.createElement(tag);if(text!==null&&text!==undefined)x.textContent=text;for(const [k,v] of Object.entries(attrs))x.setAttribute(k,String(v));return x;};
const b=(text,fn,attrs={})=>{const x=n('button',text,{type:'button',...attrs});x.addEventListener('click',fn);return x;};
const ORDER=['ssh','jobs','memo','guide']; // 0.14.0(D039): SSH 창 · 할 일 메모 · 연습장 안내. 0.16.1: 작업 현황 창(작업 미션·자유 실습일 때만 있음)
const wide=()=>matchMedia('(min-width:1024px)').matches,mid=()=>matchMedia('(min-width:640px)').matches;
const fsElement=()=>document.fullscreenElement||document.webkitFullscreenElement||null;
class DeskView {
 // onChange(): 다시 그리기 요청(simulator.render). onClosed(): 닫힌 뒤 포커스 복귀 등.
 constructor({onChange,onClosed}){
  this.onChange=onChange;this.onClosed=onClosed;this.isOpen=false;this.shown=new Set(ORDER);this.active='ssh';this.startOpen=false;this.saved=[];
  this.root=n('div',null,{class:'hpc-desk',role:'dialog','aria-modal':'true','aria-label':'SSH 접속 연습 — 전체 화면'});this.wasFs=false;
  this.desktop=n('div',null,{class:'hpc-desk-area'});this.taskbar=n('div',null,{class:'hpc-desk-taskbar',role:'toolbar','aria-label':'작업 표시줄'});
  this.root.append(this.desktop,this.taskbar);
  this.root.addEventListener('keydown',e=>this.keydown(e));
  window.addEventListener('popstate',()=>{const want=!!history.state?.hpcDesk;if(want&&!this.isOpen)this.openNow();else if(!want&&this.isOpen)this.closeNow();});
  const fsChange=()=>{const on=fsElement()===this.root;this.root.dataset.fullscreen=String(on);
   if(on)this.wasFs=true;else if(this.wasFs&&this.isOpen){this.wasFs=false;try{screen.orientation?.unlock?.();}catch(e){}try{navigator.keyboard?.unlock?.();}catch(e){}this.leave();return;}
   if(on){try{screen.orientation?.lock?.('landscape')?.catch?.(()=>{});}catch(e){}try{navigator.keyboard?.lock?.(['Escape'])?.catch?.(()=>{});}catch(e){}}
   else{try{screen.orientation?.unlock?.();}catch(e){}try{navigator.keyboard?.unlock?.();}catch(e){}}
   if(this.isOpen)this.onChange();};
  document.addEventListener('fullscreenchange',fsChange);document.addEventListener('webkitfullscreenchange',fsChange);
  for(const q of ['(min-width:1024px)','(min-width:640px)'])matchMedia(q).addEventListener?.('change',()=>{if(!this.isOpen)return;if(this.layout()==='phone')this.shown=new Set([this.active]);else this.shown=new Set(ORDER);this.onChange();});
  this.root.addEventListener('pointerdown',e=>{if(this.startOpen&&!e.target.closest('[data-hpc-desk-start],[data-hpc-desk="start"]')){this.startOpen=false;this.onChange();}});
 }
 get fsSupported(){const el=this.root;return !!((document.fullscreenEnabled||document.webkitFullscreenEnabled)&&(el.requestFullscreen||el.webkitRequestFullscreen));}
 get isFullscreen(){return fsElement()===this.root;}
 layout(){return wide()?'wide':mid()?'mid':'phone';}
 // 페이지를 불러올 때 history.state에 열림이 남아 있으면(새로고침) 전체 화면 없이 연다.
 restore(){if(history.state?.hpcDesk&&!this.isOpen)this.openNow(false);}
 // 1: 「전체 화면」 단추. 같은 클릭 안에서 전체 화면을 요청한다(사용자 동작 필요).
 enter(withFullscreen=true){if(!history.state?.hpcDesk)history.pushState({...(history.state||{}),hpcDesk:true},'');this.openNow();if(withFullscreen)this.requestFullscreen();}
 openNow(){this.isOpen=true;this.shown=this.layout()==='phone'?new Set([this.active]):new Set(ORDER);this.startOpen=false;document.documentElement.classList.add('hpc-desk-lock');this.onChange();this.setBackground(true);this.focusWindow(this.active);}
 // 「나가기」: 기록을 한 칸 뒤로(popstate가 닫음). 앞 기록이 없으면(복제한 탭 등) 300ms 뒤 직접 닫는다.
 leave(){if(history.state?.hpcDesk){history.back();setTimeout(()=>{if(this.isOpen&&history.state?.hpcDesk){history.replaceState({...history.state,hpcDesk:false},'');this.closeNow();}},300);}else this.closeNow();}
 closeNow(){this.wasFs=false;this.exitFullscreen();this.setBackground(false);this.isOpen=false;this.startOpen=false;document.documentElement.classList.remove('hpc-desk-lock');this.onChange();this.onClosed?.();}
 requestFullscreen(){const el=this.root,fn=el.requestFullscreen||el.webkitRequestFullscreen;if(!fn||!this.fsSupported)return;try{const r=fn.call(el,{navigationUI:'hide'});r?.catch?.(()=>{});}catch(e){}}
 exitFullscreen(){if(!this.isFullscreen)return;const fn=document.exitFullscreen||document.webkitExitFullscreen;try{const r=fn?.call(document);r?.catch?.(()=>{});}catch(e){}}
 toggleFullscreen(){if(this.isFullscreen)this.exitFullscreen();else this.requestFullscreen();}
 // 레이어 바깥(root에서 body까지 조상의 형제)은 inert + aria-hidden. 닫을 때 원래 값으로.
 setBackground(on){
  if(on){this.saved=[];let child=this.root;while(child&&child!==document.body&&child.parentElement){for(const s of child.parentElement.children){if(s===child||['SCRIPT','STYLE','DIALOG','TEMPLATE'].includes(s.tagName)||s.id==='hpc-dialog')continue;this.saved.push([s,s.hasAttribute('inert'),s.getAttribute('aria-hidden')]);s.setAttribute('inert','');s.setAttribute('aria-hidden','true');}child=child.parentElement;}}
  else{for(const [s,inert,hidden] of this.saved){if(!inert)s.removeAttribute('inert');if(hidden===null)s.removeAttribute('aria-hidden');else s.setAttribute('aria-hidden',hidden);}this.saved=[];}
 }
 focusWindow(id){requestAnimationFrame(()=>this.root.querySelector('[data-hpc-desk-win="'+id+'"]')?.focus({preventScroll:true}));}
 // 9~12: 작업 표시줄 창 단추.
 toggle(id){
  if(this.layout()==='phone'){this.shown=new Set([id]);this.active=id;}
  else if(!this.shown.has(id)){this.shown.add(id);this.active=id;}
  else if(this.active!==id)this.active=id;
  else if(this.shown.size>1){this.shown.delete(id);this.active=(this.ids||ORDER).find(x=>this.shown.has(x));}
  this.onChange();this.focusWindow(this.active);
 }
 // 13: F6 / Shift+F6 = 보이는 창 다음/이전(좁은 화면은 다음 창으로 바꿔 보임).
 cycle(step){const ids=this.ids||ORDER,list=this.layout()==='phone'?ids:ids.filter(x=>this.shown.has(x));const i=list.indexOf(this.active),next=list[(i+step+list.length)%list.length];if(this.layout()==='phone')this.shown=new Set([next]);this.active=next;this.onChange();this.focusWindow(next);}
 keydown(e){
  if(e.target.closest?.('#hpc-dialog'))return;
  if(e.key==='F6'){e.preventDefault();this.cycle(e.shiftKey?-1:1);return;}
  if(e.key==='Escape'&&this.startOpen&&e.target.closest('[data-hpc-desk-start]')){e.preventDefault();this.startOpen=false;this.onChange();requestAnimationFrame(()=>this.root.querySelector('[data-hpc-desk="start"]')?.focus());return;}
  if(e.key==='Tab'&&!e.defaultPrevented&&!e.target.closest('.xterm'))H.trapTab(this.root,e);
 }
 frame(id,title,icon,body){
  const titleId='hpc-desk-title-'+id,win=n('section',null,{class:'hpc-desk-win','data-hpc-desk-win':id,'aria-labelledby':titleId,tabindex:'-1'});win.hidden=!this.shown.has(id);if(this.active===id)win.classList.add('is-active');
  win.addEventListener('focusin',()=>{if(this.active!==id){this.active=id;this.root.querySelectorAll('.hpc-desk-win').forEach(w=>w.classList.toggle('is-active',w===win));this.root.querySelectorAll('[data-hpc-desk^="win:"]').forEach(t=>t.classList.toggle('is-active',t.dataset.hpcDesk==='win:'+id));}});
  const bar=n('div',null,{class:'hpc-desk-titlebar'}),h=n('h2',null,{id:titleId});h.append(H.uiIcon(icon),n('span',title));bar.append(h);
  if(this.layout()!=='phone'&&this.shown.size>1)bar.append(b('_',()=>this.toggle(id),{class:'hpc-desk-min','aria-label':title+' 창 숨기기','data-hpc-desk-min':id}));
  // 창 내용은 넘치면 스크롤된다. 키보드로도 스크롤할 수 있게 포커스 가능 영역 + 이름.
  const content=n('div',null,{class:'hpc-desk-body',tabindex:'0',role:'region','aria-label':title+' 내용'});content.append(...[].concat(body).filter(Boolean));win.append(bar,content);return win;
 }
 // simulator.render()가 부른다. windows=[{id,title,icon,body}], start=시작 메뉴 내용, tray=[요소] (VPN 단추 등).
 draw({windows,start,tray=[],rail=null}){
  const L=this.layout();this.root.dataset.layout=L;this.root.dataset.fullscreen=String(this.isFullscreen);
  // 넓음·중간: SSH 창 + 보조 창 묶음(넓음=오른쪽 열, 중간=아래 줄). 좁음: 창을 그대로(한 번에 하나).
  const frames=windows.map(w=>this.frame(w.id,w.title,w.icon,w.body));
  // 0.14.1: rail(미션과 진도)은 넓음·중간 배치에서 맨 왼쪽 열. 좁음은 시작 메뉴로.
   this.ids=windows.map(w=>w.id);
   const lead=rail&&L!=='phone'?[rail]:[];
   if(L==='phone')this.desktop.replaceChildren(...frames);
   else{const side=n('div',null,{class:'hpc-desk-side'});const rest=frames.slice(1);side.append(...rest);side.hidden=rest.every(f=>f.hidden);const work=n('div',null,{class:'hpc-desk-work'});
    // 0.16.1: 크기 조절(넓은 배치). 미션 칸 폭·오른쪽 칸 폭·오른쪽 창 높이. 크기는 이 브라우저에 기억(H.layoutPrefs).
    if(L==='wide'&&H.splitter){const P=H.layoutPrefs,area=this.desktop;
     const rw=P.get('rail'),sw=P.get('side');if(rail&&rw)rail.style.flex='0 0 '+rw+'px';if(sw)side.style.flex='0 0 '+sw+'px';
     const vis=rest.filter(f=>!f.hidden),heights=P.get('heights')||{};vis.forEach((f,i)=>{const h=heights[f.dataset.hpcDeskWin];if(h&&i<vis.length-1)f.style.flex='0 0 '+h+'px';});
     const kids=[];vis.forEach((f,i)=>{kids.push(f);if(i<vis.length-1){const id=f.dataset.hpcDeskWin;kids.push(H.splitter({axis:'y',label:f.querySelector('h2')?.textContent.trim()+' 창 높이',size:()=>f.getBoundingClientRect().height,min:()=>90,max:()=>Math.max(120,side.getBoundingClientRect().height-100*(vis.length-1-i)),apply:v=>{f.style.flex='0 0 '+v+'px';},save:v=>{const h=P.get('heights')||{};h[id]=v;P.set('heights',h);},reset:()=>{f.style.flex='';const h=P.get('heights')||{};delete h[id];P.set('heights',h);}}));}});
     side.replaceChildren(...kids,...rest.filter(f=>f.hidden));
     const sideSplit=H.splitter({axis:'x',dir:-1,label:'오른쪽 창 묶음 폭',size:()=>side.getBoundingClientRect().width,min:()=>240,max:()=>Math.max(260,work.getBoundingClientRect().width-420),apply:v=>{side.style.flex='0 0 '+v+'px';},save:v=>P.set('side',v),reset:()=>{side.style.flex='';P.set('side',undefined);}});
     work.append(frames[0]);if(!side.hidden)work.append(sideSplit);work.append(side);
     if(rail){const railSplit=H.splitter({axis:'x',label:'미션과 진도 칸 폭',size:()=>rail.getBoundingClientRect().width,min:()=>170,max:()=>Math.max(200,area.getBoundingClientRect().width*.4),apply:v=>{rail.style.flex='0 0 '+v+'px';},save:v=>P.set('rail',v),reset:()=>{rail.style.flex='';P.set('rail',undefined);}});this.desktop.replaceChildren(rail,railSplit,work);}
     else this.desktop.replaceChildren(work);}
    else{work.append(frames[0],side);this.desktop.replaceChildren(...lead,work);}}
  const startBtn=b('시작',()=>{this.startOpen=!this.startOpen;this.onChange();if(this.startOpen)requestAnimationFrame(()=>this.root.querySelector('[data-hpc-desk-start] button')?.focus());},{class:'hpc-desk-startbtn','data-hpc-desk':'start','aria-expanded':String(this.startOpen),'aria-controls':'hpc-desk-start'});startBtn.prepend(H.uiIcon('start'));
  const tasks=n('div',null,{class:'hpc-desk-tasks',role:'group','aria-label':'열린 창'});
  for(const w of windows){const t=b(w.title,()=>this.toggle(w.id),{'data-hpc-desk':'win:'+w.id,'aria-pressed':String(this.shown.has(w.id))});t.prepend(H.uiIcon(w.icon));if(this.active===w.id&&this.shown.has(w.id))t.classList.add('is-active');tasks.append(t);}
  const trayBox=n('div',null,{class:'hpc-desk-tray'});trayBox.append(...tray);
  if(this.fsSupported&&!this.isFullscreen){const fs=b('전체 화면',()=>this.requestFullscreen(),{'data-hpc-desk':'fullscreen'});fs.prepend(H.uiIcon('fullscreen'));trayBox.append(fs);}
  trayBox.append(n('span','예시 화면',{class:'hpc-desk-label'}));
  const leave=b('나가기',()=>this.leave(),{'data-hpc-desk':'leave',class:'hpc-desk-leave'});leave.prepend(H.uiIcon('exit'));trayBox.append(leave);
  const children=[startBtn,tasks,trayBox];
  if(this.startOpen&&start){const menu=n('div',null,{id:'hpc-desk-start',class:'hpc-desk-start','data-hpc-desk-start':'true',role:'region','aria-label':'시작 메뉴'});menu.append(...[].concat(start));children.unshift(menu);}
  this.taskbar.replaceChildren(...children);
 }
}
H.DeskView=DeskView;
})(window.HPCTraining);
