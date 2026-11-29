(function(H){
'use strict';
/* 0.14.0(D039): 화면 공용 도우미(대화상자·확인 창·아이콘·단추)만 남겼다. 접속 절차의 세션 설정 창(sessionDialog)은 뺐다. */
const node=(tag,text)=>{const n=document.createElement(tag);if(text)n.textContent=text;return n;};
// 다시 그리기로 요소가 바뀌었으면 같은 id 또는 첫 data-* 속성으로 새 요소를 찾는다(대화상자 닫은 뒤 원래 위치 복귀, simulator.js 다시 그린 뒤 포커스 복원).
const findAgain=el=>{if(!el)return null;if(el.isConnected)return el;if(el.id)return document.getElementById(el.id);const entry=Object.entries(el.dataset||{})[0];if(!entry)return null;const attr='data-'+entry[0].replace(/[A-Z]/g,c=>'-'+c.toLowerCase());return document.querySelector('['+attr+'="'+CSS.escape(entry[1])+'"]');};
// 프로그램 창 아이콘(24×24 선 그림). 장식이므로 aria-hidden. 글자 이름은 버튼의 글자 노드가 그대로 맡는다.
const ICONS=Object.freeze({
 terminal:'M4 5H20V19H4ZM8 9L11 12L8 15M13 15H17',saved:'M5 4H17L20 7V20H5ZM8 4V10H16V4',view:'M3 6H21V18H3ZM9 6V18',split:'M3 5H21V19H3ZM12 5V19',
 settings:'M4 7H20M4 12H20M4 17H20M8 4V10M16 9V15M10 14V20',help:'M9 8Q12 3 16 8Q18 11 12 13V15M12 18V20',exit:'M5 4H12V20H5M10 12H21M17 8L21 12L17 16',
 home:'M4 11L12 4L20 11M6 9.5V20H18V9.5M10 20V14H14V20',server:'M4 4H20V10H4ZM4 14H20V20H4ZM7.5 7H8.5M7.5 17H8.5',
 folder:'M3 6H10L12 8H21V19H3Z',file:'M6 3H14L19 8V21H6ZM14 3V8H19',transfer:'M3 6H10L12 8H21V19H3ZM9 13H15M13 11L15 13L13 15',
 up:'M12 19V5M6 11L12 5L18 11',refresh:'M20 12A8 8 0 1 1 17.7 6.3M20 4V9H15',mkdir:'M3 6H10L12 8H21V19H3ZM12 11V16M9.5 13.5H14.5',
 upload:'M12 16V4M7 9L12 4L17 9M4 20H20',download:'M12 4V16M7 11L12 16L17 11M4 20H20',delete:'M5 7H19M10 7V4H14V7M7 7L8 20H16L17 7',
 eye:'M2 12Q12 3 22 12Q12 21 2 12ZM12 9.5A2.5 2.5 0 1 0 12 14.5A2.5 2.5 0 1 0 12 9.5',monitor:'M3 4H21V16H3ZM8 20H16M12 16V20',
 plug:'M9 3V8M15 3V8M6 8H18V11A6 6 0 0 1 6 11ZM12 17V21',
 expand:'M4 9V4H9M15 4H20V9M20 15V20H15M9 20H4V15',note:'M5 4H19V15L14 20H5ZM14 20V15H19M8 9H16M8 12H13',letter:'M3 6H21V18H3ZM3 6L12 13L21 6',start:'M4 4H11V11H4ZM13 4H20V11H13ZM4 13H11V20H4ZM13 13H20V20H13',shield:'M12 3L20 6V12Q20 18 12 21Q4 18 4 12V6Z',fullscreen:'M3 8V3H8M16 3H21V8M21 16V21H16M8 21H3V16M8 8H16V16H8Z',globe:'M12 3A9 9 0 1 0 12 21A9 9 0 1 0 12 3M3 12H21M12 3Q16 12 12 21Q8 12 12 3'
});
function icon(name){const NS='http://www.w3.org/2000/svg',svg=document.createElementNS(NS,'svg');svg.setAttribute('viewBox','0 0 24 24');svg.setAttribute('aria-hidden','true');svg.setAttribute('focusable','false');svg.setAttribute('class','hpc-icon');const path=document.createElementNS(NS,'path');path.setAttribute('d',ICONS[name]||ICONS.file);svg.append(path);return svg;}
// 대화상자 아래 단추 줄(오른쪽 정렬). 마지막 단추가 대화상자의 마지막 포커스 항목이 된다(Tab 가둠 순환).
function actions(...buttons){const row=node('div');row.className='hpc-dialog-actions';row.append(...buttons);return row;}
// build(d, close)는 <dialog> 자체를 받는다(cancel 사건·Tab 가둠이 d에 걸림). id는 테마 단추 규칙보다 앞서는 스타일 범위로 쓴다.
// Tab 가둠(대화상자·크게 보기 레이어 공용): 보이는 포커스 항목 처음↔끝 순환. 처리했으면 true.
function trapTab(container,e){if(e.key!=='Tab')return false;const items=[...container.querySelectorAll('button,input,select,textarea,a[href],[tabindex="0"]')].filter(x=>!x.disabled&&x.tabIndex>=0&&!x.closest('[hidden],[inert]')&&x.getClientRects().length);if(!items.length)return false;const first=items[0],last=items.at(-1);if(e.shiftKey&&document.activeElement===first){e.preventDefault();last.focus();return true;}if(!e.shiftKey&&document.activeElement===last){e.preventDefault();first.focus();return true;}return false;}
function modal(title,build,returnTo){const d=node('dialog');d.className='hpc-session-dialog';d.id='hpc-dialog';const heading=node('h2',title);heading.id='hpc-dialog-title';d.setAttribute('aria-labelledby',heading.id);d.append(heading);const close=()=>{d.close();d.remove();(findAgain(returnTo)||document.querySelector('[data-new-session]'))?.focus();};build(d,close);(document.fullscreenElement||document.webkitFullscreenElement||document.body).append(d);d.addEventListener('cancel',e=>{e.preventDefault();close();});d.addEventListener('keydown',e=>trapTab(d,e));d.showModal();return d;}
// 운37(0.6.1): 화면 안 확인 대화상자. 브라우저 confirm() 대신 쓰며 「크게 보기」 전체 화면 안에서도 보인다(modal이 전체 화면 요소에 붙음).
// Promise<boolean>: 확인=true, 취소·Esc·닫기=false. 지우는 동작이 많아 처음 포커스는 「취소」.
function ask(message,opts={}){return new Promise(resolve=>{let done=false;const finish=v=>{if(done)return;done=true;resolve(v);};
 modal(opts.title||'확인',(d,close)=>{d.classList.add('hpc-confirm');d.dataset.hpcConfirm='true';const p=node('p',message);p.id='hpc-dialog-desc';d.setAttribute('aria-describedby',p.id);
  const yes=button(opts.ok||'확인',()=>{finish(true);close();});yes.className='hpc-btn-primary';yes.dataset.hpcConfirmOk='true';const no=button(opts.cancel||'취소',()=>{finish(false);close();});no.dataset.hpcConfirmCancel='true';
  d.append(p,actions(yes,no));d.addEventListener('close',()=>finish(false));setTimeout(()=>no.focus(),0);},opts.returnTo||document.activeElement);});}
function button(text,fn){const b=node('button',text);b.type='button';b.onclick=fn;return b;}
// 0.16.1: 크기 조절 손잡이(창·칸 경계). 마우스로 끌기, 방향키(±20px, Shift ±60px), Home·End(최소·최대), 두 번 누르기(기본 크기).
// o = {axis:'x'|'y', label, size()(지금 px), min(), max(), apply(px), save(px), reset(), dir(1|-1: 끄는 쪽이 커지는 방향)}
const LAYOUT_KEY='hpc-sim:layout:v1';
const layout={get(k){try{const v=JSON.parse(localStorage.getItem(LAYOUT_KEY)||'{}');return v&&typeof v==='object'?v[k]:undefined;}catch(_){return undefined;}},
 set(k,val){try{const v=JSON.parse(localStorage.getItem(LAYOUT_KEY)||'{}')||{};if(val===undefined)delete v[k];else v[k]=val;localStorage.setItem(LAYOUT_KEY,JSON.stringify(v));}catch(_){}},
 clear(){try{localStorage.removeItem(LAYOUT_KEY);}catch(_){}}};
function splitter(o){const el=node('div');el.className='hpc-split hpc-split--'+o.axis;el.tabIndex=0;el.setAttribute('role','separator');el.setAttribute('aria-orientation',o.axis==='x'?'vertical':'horizontal');el.setAttribute('aria-label',o.label);el.title=o.label+' (끌기·방향키, 두 번 누르면 기본 크기)';
 const dir=o.dir||1,clamp=v=>Math.round(Math.max(o.min(),Math.min(o.max(),v)));
 const mark=()=>{const v=Math.round(o.size());el.setAttribute('aria-valuenow',String(v));el.setAttribute('aria-valuemin',String(Math.round(o.min())));el.setAttribute('aria-valuemax',String(Math.round(o.max())));};
 const set=(v,save)=>{v=clamp(v);o.apply(v);mark();if(save)o.save(v);};
 el.addEventListener('pointerdown',e=>{if(e.button!==0)return;e.preventDefault();el.setPointerCapture?.(e.pointerId);const start=o.axis==='x'?e.clientX:e.clientY,base=o.size();el.classList.add('is-drag');document.documentElement.classList.add('hpc-split-dragging');
  const move=ev=>set(base+dir*((o.axis==='x'?ev.clientX:ev.clientY)-start),false);
  const up=()=>{el.removeEventListener('pointermove',move);el.removeEventListener('pointerup',up);el.removeEventListener('pointercancel',up);el.classList.remove('is-drag');document.documentElement.classList.remove('hpc-split-dragging');set(o.size(),true);};
  el.addEventListener('pointermove',move);el.addEventListener('pointerup',up);el.addEventListener('pointercancel',up);});
 el.addEventListener('keydown',e=>{const step=e.shiftKey?60:20,keys=o.axis==='x'?{ArrowLeft:-1,ArrowRight:1}:{ArrowUp:-1,ArrowDown:1};
  if(keys[e.key]!==undefined){e.preventDefault();set(o.size()+dir*keys[e.key]*step,true);}else if(e.key==='Home'){e.preventDefault();set(o.min(),true);}else if(e.key==='End'){e.preventDefault();set(o.max(),true);}
  else if(e.key==='Enter'){e.preventDefault();o.reset();mark();}});
 el.addEventListener('dblclick',()=>{o.reset();mark();});
 requestAnimationFrame(mark);return el;}
H.findAgain=findAgain;H.trapTab=trapTab;H.modal=modal;H.ask=ask;H.uiButton=button;H.uiNode=node;H.uiIcon=icon;H.uiActions=actions;H.splitter=splitter;H.layoutPrefs=layout;
})(window.HPCTraining);
