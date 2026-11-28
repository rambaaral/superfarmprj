(function(H){
'use strict';
/* 0.14.0(D039): SSH 접속 프로그램 모양의 창(제목줄·메뉴·도구 막대·사이드바·홈/세션 탭·상태 표시줄)은 그대로 두고,
   접속 절차(세션 창·호스트 키·로그인·비밀번호·OTP·비밀번호 저장·VPN)는 뺐다. 탭을 열면 바로 로그인 노드 셸이 뜬다.
   exit 로 세션이 끝난 탭은 「탭 닫기 / 다시 접속」만 보인다. 저장 세션은 연습 서버 하나(hpc.example.ac.kr, user01)뿐이다. */
const n=H.uiNode,b=H.uiButton;
const FONT_KEY='hpc-sim:font:v1';
const STATE_LABEL=Object.freeze({connected:'연결됨',closed:'세션 끝남'});
// 도움말 단축키 표. 실제로 동작하는 키만 적는다(터미널 키는 terminal-view.js, 탭·메뉴·끝남 칸 키는 이 파일).
const SHORTCUTS=Object.freeze([
 ['Esc 다음 Tab','터미널에서 다음 항목으로 나가기 (이전 항목은 Esc 다음 Shift+Tab)'],
 ['F6 / Shift+F6','전체 화면에서 다음 / 이전 창'],
 ['Esc','열린 메뉴·대화상자 닫기 (메뉴 버튼·원래 위치로 돌아감)'],
 ['← / →','탭 목록에서 탭 이동 (홈·세션 탭, 사이드바 탭)'],
 ['Ctrl+PageUp / Ctrl+PageDown','홈·세션 탭 목록에서 이전/다음 탭'],
 ['Enter / R','세션이 끝난 탭에서 탭 닫기 / 다시 접속'],
 ['← / →, Home / End, Delete, Backspace','터미널 입력 줄 편집'],
 ['Ctrl+A / Ctrl+E','터미널 줄 처음 / 줄 끝'],
 ['Ctrl+U / Ctrl+K','터미널 커서 앞 / 커서 뒤 지우기'],
 ['Ctrl+L','터미널 화면 지우기'],
 ['↑ / ↓','터미널 명령 기록'],
 ['Tab','터미널 경로·명령 이름 완성 (후보가 여럿이면 두 번째 Tab에 목록)'],
 ['Ctrl+C','선택이 없으면 입력 중단, 선택이 있으면 복사'],
 ['Ctrl+Shift+C / Ctrl+Shift+V','복사 / 붙여넣기'],
 ['끌어 선택','복사'],
 ['Ctrl+V / Shift+Insert','붙여넣기'],
 ['Ctrl+O / Ctrl+X','nano 편집 창 저장 / 닫기'],
 ['i · Esc · :wq · :q! · dd · u','vi 편집 창: 입력 모드 · 명령 모드 · 저장 후 끝 · 저장 안 하고 끝 · 줄 지우기 · 되돌리기'],
 ['Enter (SFTP 목록)','폴더 열기 · 파일 읽기 전용 보기']
]);
const readFont=()=>{try{const v=Number(localStorage.getItem(FONT_KEY));return [12,14,16,18,20].includes(v)?v:14;}catch(_){return 14;}};
class AppShell {
 constructor(engine,changed,output,options={}){this.engine=engine;this.changed=changed;this.output=output;this.options=options;this.home=false;this.sidebar=true;this._font=readFont();this.openMenu=null;
  this.tabs=[{shell:engine.defaultShell}];this.split=false;this.sideTab='sftp';this.connectedAt=new Map();
  this.sftp=H.SftpPanel?new H.SftpPanel(engine,{onChange:()=>this.changed(),notice:t=>options.notice?.(t),save:x=>options.save?.(x),explainFor:p=>options.explainFor?.(p)}):null;
  document.addEventListener('pointerdown',event=>{if(this.openMenu&&!event.target.closest?.('[data-hpc-menu-box]'))this.setMenu(null);});}
 get font(){return this._font;}
 set font(v){this._font=v;try{localStorage.setItem(FONT_KEY,String(v));}catch(_){}}
 clearStored(){try{localStorage.removeItem(FONT_KEY);}catch(_){}this._font=14;H.layoutPrefs&&H.layoutPrefs.clear();}
 get activeTab(){return this.tabs.find(t=>t.shell===this.engine.activeShell)||this.tabs[0];}
 // 미션 옮기기·진도 지우기·모드 바꾸기 뒤: 첫 탭만 남긴다(엔진이 새 셸을 만들었으면 그 셸로).
 resetTabs(){this.tabs=[{shell:this.engine.defaultShell}];this.engine.select(this.engine.defaultShell);this.split=false;this.home=false;this.connectedAt.clear();this.sftp?.reset();}
 selectTab(tab){this.engine.select(tab.shell);this.home=false;this.changed();}
 // 새 세션 = 로그인된 새 탭(최대 4). 접속 안내 줄을 먼저 보여 준다.
 newTab(){if(!this.engine.canOpenShell()){this.output('세션 탭은 최대 4개까지 엽니다.');return;}const shell=this.engine.createShell();this.tabs.push({shell});this.engine.select(shell);this.home=false;this.options.opened?.(shell);this.changed();}
 // 다시 접속(R): 같은 탭에 새 로그인 셸. 파일은 그대로, 환경 변수·모듈·폴더 위치는 처음으로.
 reconnect(tab=this.activeTab){this.engine.reconnect(tab.shell);this.engine.select(tab.shell);this.home=false;this.options.opened?.(tab.shell);this.changed();}
 setMenu(name,focus){this.openMenu=name;document.querySelectorAll('.hpc-app-shell [data-hpc-menu]').forEach(t=>{const open=t.dataset.hpcMenu===name;t.setAttribute('aria-expanded',String(open));t.nextElementSibling.hidden=!open;});if(focus)[...document.querySelectorAll('.hpc-app-shell [data-hpc-menu]')].find(t=>t.dataset.hpcMenu===focus)?.focus();}
 sessionLabel(tab=this.tabs[0]){const e=this.engine,i=this.tabs.indexOf(tab);return (i+1)+'. '+e.e.login_host+' ('+e.e.user+')';}
 tabId(tab,kind){const i=this.tabs.indexOf(tab);return 'hpc-center-'+kind+'-session'+(i?'-'+(i+1):'');}
 // 세션 탭 닫기: 연결됨이면 확인 뒤 끝냄. 첫 탭은 홈으로 돌아가고(탭은 남김, 다시 접속으로 열 수 있음), 다른 탭은 없앤다.
 closeTab(tab=this.home?this.tabs[0]:this.activeTab,confirmed=false){const e=this.engine,s=tab.shell;
  if(s.connection==='connected'&&!confirmed){H.ask('연결된 세션을 끝낼까요?').then(ok=>{if(ok&&this.tabs.includes(tab))this.closeTab(tab,true);});return;}
  if(tab!==this.tabs[0]){const i=this.tabs.indexOf(tab);this.tabs.splice(i,1);e.closeShell(s);e.select(this.tabs[Math.max(0,i-1)].shell);if(this.tabs.length<2)this.split=false;this.changed();document.getElementById(this.tabId(this.activeTab,'tab'))?.focus();return;}
  s.connection='closed';this.home=true;this.changed();document.querySelector('[data-hpc-home-new]')?.focus();}
 // 세션이 끝난 탭(exit·끝내기): 탭 닫기 · 다시 접속.
 panel(parent){const e=this.engine,p=n('section');p.setAttribute('aria-label','SSH 세션');p.dataset.hpcState=e.connection;parent.append(p);
  if(e.connection==='closed'){p.tabIndex=0;p.append(n('pre','Connection to '+e.e.login_host+' closed.'),n('p','세션이 끝났습니다 · Enter=탭 닫기 · R=다시 접속'),b('탭 닫기',()=>this.closeTab(this.activeTab,true)),b('다시 접속',()=>this.reconnect()));p.onkeydown=event=>{if(event.target!==p)return;if(event.key==='Enter'){event.preventDefault();this.closeTab(this.activeTab,true);}else if(event.key.toLowerCase()==='r'){event.preventDefault();this.reconnect();}};}
 }
 tabKeys(list,ids,current,select){list.addEventListener('keydown',event=>{const step={ArrowLeft:-1,ArrowUp:-1,ArrowRight:1,ArrowDown:1}[event.key]??(event.ctrlKey&&event.key==='PageUp'?-1:event.ctrlKey&&event.key==='PageDown'?1:0);let next;if(step)next=(current+step+ids.length)%ids.length;else if(event.key==='Home')next=0;else if(event.key==='End')next=ids.length-1;else return;event.preventDefault();if(next!==current)select(next);document.getElementById(ids[next])?.focus();});}
 tab(text,id,panel,selected,fn){const t=b(text,fn);t.id=id;t.setAttribute('role','tab');t.setAttribute('aria-controls',panel);t.setAttribute('aria-selected',String(selected));t.tabIndex=selected?0:-1;return t;}
 dot(state){const d=n('span');d.className='hpc-dot';d.dataset.hpcDot=state;d.setAttribute('aria-hidden','true');return d;}
 tabpanel(id,tab,hidden){const p=n('div');p.id=id;p.setAttribute('role','tabpanel');p.setAttribute('aria-labelledby',tab);p.hidden=hidden;return p;}
 canSplit(){return this.tabs.length>1&&matchMedia('(min-width:1024px)').matches;}
 // 첫 탭을 다시 쓸 수 있으면(끝난 상태) 다시 접속, 아니면 새 탭.
 openSession(){const first=this.tabs[0];if(first.shell.connection==='closed'){this.reconnect(first);return;}this.newTab();}
 // 화면 전체. contentFor(shell)는 그 탭(셸)의 작업 영역 요소를 돌려준다(simulator.js). 활성 탭과, 나누기면 짝 탭만 그린다.
 wrap(contentFor,notice){const e=this.engine,root=n('section');root.className='hpc-app-shell';root.setAttribute('aria-label','SSH 접속 프로그램 (연습)');{const title=n('h2'),note=n('span','— 실제 서버에 연결되지 않습니다');note.className='hpc-title-note';title.append(H.uiIcon('terminal'),'SSH 접속 프로그램 (연습) ',note);root.append(title);}
  for(const t of this.tabs){if(t.shell.connection==='connected'&&!this.connectedAt.has(t.shell))this.connectedAt.set(t.shell,Date.now());if(t.shell.connection!=='connected')this.connectedAt.delete(t.shell);}
  const help=()=>H.modal('도움말',(d,close)=>{const table=n('table');table.className='hpc-shortcuts';const caption=n('caption','단축키');const head=n('tr');head.append(n('th','키'),n('th','동작'));head.children[0].scope='col';head.children[1].scope='col';const thead=n('thead'),tbody=n('tbody');thead.append(head);SHORTCUTS.forEach(([key,what])=>{const row=n('tr'),k=n('th',key);k.scope='row';row.append(k,n('td',what));tbody.append(row);});table.append(caption,thead,tbody);const notes=n('ul');['Ctrl+W는 브라우저 탭을 닫습니다. 이 연습에서는 쓰지 않습니다.','이 화면은 연습용이며 입력한 명령은 서버로 가지 않습니다.','명령 목록은 터미널에서 help 를 입력하면 나옵니다.'].forEach(t=>notes.append(n('li',t)));d.append(table,notes,H.uiActions(b('닫기',close)));},document.activeElement);
  const settings=()=>H.modal('설정',(d,close)=>{const input=n('select');input.id='hpc-settings-font';input.setAttribute('aria-label','글자 크기');const label=n('label','글자 크기');label.htmlFor=input.id;[12,14,16,18,20].forEach(size=>{const option=n('option',String(size));option.value=size;input.append(option);});input.value=this.font;input.onchange=()=>{this.font=Number(input.value);this.changed();};d.append(label,input,H.uiActions(b('닫기',close)));},document.activeElement);
  const end=()=>{const tab=this.activeTab;if(tab.shell.connection!=='connected')return;H.ask('연결된 세션을 끝낼까요?').then(ok=>{if(ok&&tab.shell.connection==='connected'){tab.shell.connection='closed';this.output('Connection to '+e.e.login_host+' closed.');this.changed();}});};
  const splitToggle=()=>{this.split=!this.split;this.changed();};
  const actions={'새 세션':()=>this.openSession(),'새 탭':()=>this.newTab(),'저장 세션 보기':()=>{this.sidebar=true;this.sideTab='sessions';this.changed();},'사이드바 보이기/숨기기':()=>{this.sidebar=!this.sidebar;this.changed();},'나누기':splitToggle,'글자 크기':settings,'단축키·도움말':help,'끝내기':end};
  const viewItems=['사이드바 보이기/숨기기',...(this.canSplit()?['나누기']:[])];
  const menus=n('nav');menus.setAttribute('aria-label','프로그램 메뉴');[['터미널',['끝내기']],['세션',['새 세션',...(e.canOpenShell()?['새 탭']:[]),'저장 세션 보기']],['보기',viewItems],['도구',['단축키·도움말']],['설정',['글자 크기']],['도움말',['단축키·도움말']]].forEach(([title,items])=>{const box=n('div'),list=n('ul'),open=this.openMenu===title,toggle=b(title,()=>this.setMenu(this.openMenu===title?null:title));toggle.dataset.hpcMenu=title;toggle.setAttribute('aria-expanded',String(open));list.hidden=!open;items.forEach(item=>{const li=n('li');li.append(b(item,()=>{this.setMenu(null,title);actions[item]();}));list.append(li);});box.onkeydown=event=>{if(event.key==='Escape'&&this.openMenu===title){event.preventDefault();event.stopPropagation();this.setMenu(null,title);}};box.dataset.hpcMenuBox='true';box.append(toggle,list);menus.append(box);});menus.append(n('small','실제 프로그램에는 다른 도구가 더 있습니다'));root.append(menus);
  const tools=n('div');tools.className='hpc-shell-toolbar';const groups=[[['세션',actions['새 세션'],'terminal'],['저장 세션',actions['저장 세션 보기'],'saved']],[['보기',actions['사이드바 보이기/숨기기'],'view'],...(this.canSplit()?[['나누기',splitToggle,'split']]:[])],[['설정',settings,'settings'],['도움말',help,'help']]];
  const tool=([title,fn,icon])=>{const button=b(title,fn);if(title==='세션')button.dataset.newSession='true';button.dataset.hpcTool=title;if(title==='나누기')button.setAttribute('aria-pressed',String(this.split));button.prepend(H.uiIcon(icon));return button;};
  const sep=()=>{const s=n('span');s.className='hpc-tool-sep';s.setAttribute('aria-hidden','true');return s;};
  groups.forEach((group,i)=>{if(i)tools.append(sep());group.forEach(x=>tools.append(tool(x)));});
  const spacer=n('span');spacer.className='hpc-tool-spacer';spacer.setAttribute('aria-hidden','true');tools.append(spacer,tool(['끝내기',end,'exit']));root.append(tools);
  // 사이드바 탭 목록(세로): 세션 · SFTP.
  const body=n('div');body.className='hpc-shell-body';const side=n('aside');side.className='hpc-session-sidebar';side.hidden=!this.sidebar;const sideTabs=n('div');sideTabs.setAttribute('role','tablist');sideTabs.setAttribute('aria-label','사이드바');sideTabs.setAttribute('aria-orientation','vertical');
  const sideIds=['hpc-side-tab-sessions','hpc-side-tab-sftp'],sftpOn=this.sideTab==='sftp';
  sideTabs.append(this.tab('세션',sideIds[0],'hpc-side-panel-sessions',!sftpOn,()=>{this.sideTab='sessions';this.changed();}),this.tab('SFTP',sideIds[1],'hpc-side-panel-sftp',sftpOn,()=>{this.sideTab='sftp';this.changed();}));
  sideTabs.children[0].prepend(H.uiIcon('server'));sideTabs.children[1].prepend(H.uiIcon('transfer'));
  this.tabKeys(sideTabs,sideIds,sftpOn?1:0,i=>{this.sideTab=i?'sftp':'sessions';this.changed();});
  const sidePanel=this.tabpanel('hpc-side-panel-sessions',sideIds[0],sftpOn);sidePanel.append(n('h3','사용자 세션'));
  {const row=n('div'),connect=b('연습 서버',()=>{});row.className='hpc-saved-row';connect.className='hpc-saved-connect';const sub=n('span',e.e.login_host+':'+e.e.port+' ('+e.e.user+')');sub.className='hpc-saved-sub';sub.id='hpc-saved-sub-0';connect.setAttribute('aria-describedby',sub.id);connect.title='두 번 누르거나 Enter: 새 세션';connect.ondblclick=()=>this.openSession();connect.onkeydown=event=>{if(event.key==='Enter'){event.preventDefault();this.openSession();}};row.append(H.uiIcon('server'),connect,sub);sidePanel.append(row);}
  const sftpPanel=this.tabpanel('hpc-side-panel-sftp',sideIds[1],!sftpOn);
  if(sftpOn){if(e.connection!=='connected')sftpPanel.append(n('p','세션이 끝났습니다. 다시 접속하면 서버 폴더 목록이 보입니다.'));else this.sftp?.render(sftpPanel,e.activeShell);}
  side.append(sideTabs,sidePanel,sftpPanel);body.append(side);
  // 0.16.1: SFTP 칸 폭 조절(기억). 칸이 보일 때만.
  const sw=H.layoutPrefs&&H.layoutPrefs.get('sidebar');if(sw)side.style.flex='0 0 '+sw+'px';
  if(this.sidebar&&H.splitter)body.append(H.splitter({axis:'x',label:'SFTP 칸 폭',size:()=>side.getBoundingClientRect().width,min:()=>200,max:()=>Math.max(220,body.getBoundingClientRect().width-320),apply:v=>{side.style.flex='0 0 '+v+'px';},save:v=>H.layoutPrefs.set('sidebar',v),reset:()=>{side.style.flex='';H.layoutPrefs.set('sidebar',undefined);}}));
  // 가운데 탭: 홈 + 세션 탭(최대 4). tablist 안에는 tab만 두고 ×(활성 탭 닫기)·+(새 탭)는 밖에 둔다.
  const center=n('div');center.className='hpc-shell-center';const bar=n('div');bar.className='hpc-shell-tabs';const tablist=n('div');tablist.setAttribute('role','tablist');tablist.setAttribute('aria-label','프로그램 탭');
  const active=this.activeTab,ids=['hpc-center-tab-home',...this.tabs.map(t=>this.tabId(t,'tab'))];
  const homeTab=this.tab('홈',ids[0],'hpc-center-panel-home',this.home,()=>{this.home=true;this.changed();});homeTab.prepend(H.uiIcon('home'));tablist.append(homeTab);
  this.tabs.forEach(t=>{const tab=this.tab(this.sessionLabel(t),this.tabId(t,'tab'),this.tabId(t,'panel'),!this.home&&t===active,()=>this.selectTab(t));tab.prepend(this.dot(t.shell.connection));tablist.append(tab);});
  this.tabKeys(tablist,ids,this.home?0:1+this.tabs.indexOf(active),i=>{if(i===0){this.home=true;this.changed();}else this.selectTab(this.tabs[i-1]);});
  const closing=this.home?this.tabs[0]:active,label=this.sessionLabel(closing),closeTab=b('×',()=>this.closeTab(closing));closeTab.dataset.hpcTabClose=closing===this.tabs[0]?'true':String(this.tabs.indexOf(closing)+1);closeTab.setAttribute('aria-label',label+' 탭 닫기');closeTab.className='hpc-tab-close';bar.append(tablist,closeTab);
  if(e.canOpenShell()){const plus=b('+',()=>this.newTab());plus.className='hpc-tab-new';plus.dataset.hpcTabNew='true';plus.setAttribute('aria-label','새 탭 (새 세션)');bar.append(plus);}
  center.append(bar);
  const homePanel=this.tabpanel('hpc-center-panel-home',ids[0],!this.home);
  const fresh=b('새 세션',()=>this.openSession());fresh.dataset.hpcHomeNew='true';fresh.className='hpc-btn-primary';fresh.prepend(H.uiIcon('terminal'));homePanel.classList.add('hpc-home');homePanel.append(n('h3','홈'),fresh,n('h3','최근 세션'));
  {const list=n('ul');list.className='hpc-recent-sessions';const li=n('li');li.append(b('연습 서버 · '+e.e.login_host+' ('+e.e.user+') · 포트 '+e.e.port,()=>this.openSession()));list.append(li);homePanel.append(list);}
  const panels=n('div');panels.className='hpc-shell-panels';
  const pair=this.split&&!this.home&&this.canSplit()?this.tabs[(this.tabs.indexOf(active)+1)%this.tabs.length]:null;
  if(pair)panels.classList.add('is-split');
  center.append(homePanel);
  for(const t of this.tabs){const shown=t===active||t===pair,p=this.tabpanel(this.tabId(t,'panel'),this.tabId(t,'tab'),this.home||!shown);if(shown)p.append(e.withShell(t.shell,()=>contentFor(t.shell,t===pair)));if(t===pair)p.classList.add('is-pair');panels.append(p);}
  center.append(panels);body.append(center);root.append(body);
  // 상태 표시줄 = 바깥 .hpc-sim-notice(role=status, aria-live 하나) 안에 두 칸: 연결 정보(.hpc-sim-connection)와 일시 알림(.hpc-sim-alert).
  const status=n('footer');const live=n('span');live.className='hpc-sim-notice';live.setAttribute('role','status');live.setAttribute('aria-live','polite');
  const info=n('span');info.className='hpc-sim-connection';info.dataset.hpcConnection=e.connection;const part=(cls,text)=>{const x=n('span',text);x.className=cls;return x;};info.append(this.dot(e.connection),part('hpc-conn-state',STATE_LABEL[e.connection]||e.connection),' ',part('hpc-conn-meta',`· ${e.e.login_host} · ${e.e.user} · 연습 화면`));
  const alert=n('span',notice||'');alert.className='hpc-sim-alert';live.append(info,alert);status.append(live);root.append(status);
  if(this.sftp?.monitor&&e.connection==='connected'){const since=this.connectedAt.get(e.activeShell)||Date.now(),s=Math.floor((Date.now()-since)/1000),t=[Math.floor(s/3600),Math.floor(s/60)%60,s%60].map(x=>String(x).padStart(2,'0')).join(':');const mon=n('div');mon.className='hpc-monitor';
   const seg=(label,value,pct)=>{const s=n('span');if(label)s.append(n('span',label));if(pct!=null){const bar=n('span'),fill=n('span');bar.className='hpc-meter';bar.setAttribute('aria-hidden','true');fill.style.width=pct+'%';bar.append(fill);s.append(bar);}s.append(n('span',value));return s;};
   const tag=n('span','예시 값');tag.className='hpc-fact__tag';
   const busy=e.procs.some(p=>p.state==='R'&&e.virtual<p.end);
   mon.append(seg('',e.e.login_host),seg('CPU',busy?'78%':'12%',busy?78:12),seg('메모리',busy?'96/251 GB':'38/251 GB',busy?38:15),seg('디스크','41%',41),seg('접속',t),tag);root.append(mon);}
  return root;
 }
}
AppShell.STATE_LABEL=STATE_LABEL;AppShell.SHORTCUTS=SHORTCUTS;
H.AppShell=AppShell;
})(window.HPCTraining);
