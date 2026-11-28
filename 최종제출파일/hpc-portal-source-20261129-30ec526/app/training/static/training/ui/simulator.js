(function(){
  'use strict';
  /* 사용 모의(hpc-training 0.14.0, D039): 로그인 노드에 접속한 터미널에서 사용 교육 2장(리눅스 CLI)·3장(PBS·ALPS)을 연습한다.
     0.16.0(D043): 설계서대로 코스 A(챕터별 명령어 실습 12미션, 진도 current)·코스 B(통합 스토리 실전 7단계, 진도 currentB)·자유 실습. 코스 B는 단계가 이어지고(앞 단계를 마치면 잠금 해제), Python·R은 진짜 실행.
     화면 틀(SSH 접속 프로그램 모양·크게 보기·SFTP·편집 창·해설 창)은 예전 그대로이고, 접속 절차(VPN·세션 창·비밀번호·OTP)는 없다.
     명령은 엔진(cli-engine.js)이 just-bash 위에서 비동기로 실행한다. 실행 중에 들어온 줄은 끝난 뒤 차례로 실행한다. */
  const mount=document.getElementById('hpc-sim-app'), simRoot=document.getElementById('hpc-sim-root');
  if(!mount||!window.HPCTraining)return;
  const H=window.HPCTraining;
  const data={},config=JSON.parse(document.getElementById('hpc-training-config').textContent),GUIDED=H.CLI_MISSIONS||[],STORY=H.STORY_MISSIONS||[];let missions=GUIDED;
  // just-bash 묶음: 화면이 뜬 뒤 쉬는 시간에 받는다(첫 명령이 오면 그때 받기를 기다림).
  const loader=(()=>{let p=null;const url=config.bash&&config.bash.bundle;return ()=>p||(p=window.HPCTrainingJustBash?Promise.resolve(window.HPCTrainingJustBash):new Promise((resolve,reject)=>{const s=document.createElement('script');s.src=url;s.async=true;s.onload=()=>window.HPCTrainingJustBash?resolve(window.HPCTrainingJustBash):reject(Error('셸 묶음을 읽지 못했습니다'));s.onerror=()=>{p=null;reject(Error('셸 묶음을 받지 못했습니다'));};document.head.append(s);}));})();
  // 진도 저장 키 v4(D039: 미션이 모두 바뀜). 예전 진도(v1–v3)·예전 세션 설정(저장 세션·최근 세션·확인한 서버)은 처음 읽을 때 지운다.
  const SHARED_KEY='hpc-sim:v4',KEY=config.progress_key?SHARED_KEY+':'+config.progress_key:SHARED_KEY,OLD_KEYS=['hpc-sim:v3','hpc-sim:v2','hpc-sim:v1','hpc-sim:sessions:v1','hpc-sim:known-hosts:v1','hpc-sim:recent-sessions:v1'];
  const fresh=()=>({done:[],current:GUIDED[0]?.id||'M2-1',currentB:STORY[0]?.id||'B1',doneAt:{},mode:'guided',courseDone:false,courseDoneB:false});
  let progress=fresh(),inputMode='terminal',notice='';
  try{OLD_KEYS.forEach(k=>localStorage.removeItem(k));}catch(_){}
  const known=new Set([...GUIDED,...STORY].map(m=>m.id));
  function restore(text){try{const p=JSON.parse(text);if(!p||!Array.isArray(p.done))throw Error();p.done=p.done.filter(x=>known.has(x));p.doneAt=p.doneAt&&typeof p.doneAt==='object'?p.doneAt:{};p.mode=['sandbox','story'].includes(p.mode)?p.mode:'guided';p.current=GUIDED.some(m=>m.id===p.current)?p.current:GUIDED[0].id;p.currentB=STORY.some(m=>m.id===p.currentB)?p.currentB:(STORY[0]?.id||'B1');p.courseDone=!!p.courseDone;p.courseDoneB=!!p.courseDoneB;progress=p;}catch(e){setNotice('저장된 진도를 읽지 못해 처음부터 시작합니다.');}}
  const views=new Map(),logs=new Map();
  const viewFor=shell=>views.get(shell||engine.activeShell)||null;
  const logFor=shell=>{if(!logs.has(shell))logs.set(shell,[]);return logs.get(shell);};
  const NOTICE_MS=8000;let noticeTimer=0;
  function setNotice(text){notice=text||'';clearTimeout(noticeTimer);if(notice)noticeTimer=setTimeout(clearNotice,NOTICE_MS);const slot=mount.querySelector('.hpc-sim-alert');if(slot)slot.textContent=notice;}
  function clearNotice(){clearTimeout(noticeTimer);if(!notice)return;notice='';const slot=mount.querySelector('.hpc-sim-alert');if(slot)slot.textContent='';}
  mount.addEventListener('keydown',e=>{if(!notice||e.isComposing||e.ctrlKey||e.altKey||e.metaKey)return;if(!(e.key.length===1||e.key==='Enter'))return;if(e.target.closest?.('.hpc-sim-terminal')||e.target.id==='hpc-sim-command')clearNotice();},true);
  // 계정 구분 전(공용 키)의 진도는 누구 것인지 알 수 없어 넘겨받지 않고 지운다(QA 2026-11-26: 다른 계정의 완료 표시가 보였다).
  try{if(KEY!==SHARED_KEY)localStorage.removeItem(SHARED_KEY);const text=localStorage.getItem(KEY);if(text)restore(text);}catch(e){setNotice('저장소를 쓸 수 없어 이 탭에서만 진도를 기억합니다.');}
  const el=(tag,text,attrs={})=>{const x=document.createElement(tag);if(text!==null)x.textContent=text;Object.entries(attrs).forEach(([k,v])=>x.setAttribute(k,String(v)));return x;};
  const add=(parent,...items)=>{items.forEach(x=>x&&parent.append(x));return parent;};
  const button=(text,fn,attrs={})=>{const x=el('button',text,{type:'button',...attrs});x.addEventListener('click',fn);return x;};
  const completed=id=>progress.done.includes(id);
  let simMode=['sandbox','story'].includes(progress.mode)?progress.mode:'guided';
  if(simMode==='story'&&!STORY.length)simMode='guided';
  missions=simMode==='story'?STORY:GUIDED;
  const curKey=()=>simMode==='story'?'currentB':'current';
  const startId=()=>simMode==='sandbox'?'sandbox':progress[curKey()];
  // 0.15.0: Python·R 진짜 실행기(설정이 켜져 있고 작업자·웹어셈블리를 쓸 수 있을 때만). 받는 중 안내는 알림 줄로.
  const runtime=config.live&&H.LiveRun&&H.LiveRun.supported()?new H.LiveRun(config.live):null;
  const engine=new H.Engine(data,{start:startId(),loader,runtime,onRuntime:ev=>runtimeNotice(ev)});
  let loadTimer=0;
  function runtimeNotice(ev){
    if(ev.state==='loading'){const t0=Date.now(),sh=busy&&busy!=='tick'?busy:engine.activeShell;clearInterval(loadTimer);
      const show=()=>{setNotice(ev.text+' ('+Math.round((Date.now()-t0)/1000)+'초 지남)');clearTimeout(noticeTimer);}; /* 준비 중에는 알림을 지우지 않는다 */
      show();loadTimer=setInterval(show,1000);outputTo(sh,'(연습 안내) '+ev.text);return;}
    if(ev.state==='ready'){outputTo(busy&&busy!=='tick'?busy:engine.activeShell,ev.text);return;}
    if(loadTimer){clearInterval(loadTimer);loadTimer=0;clearNotice();}
  }
  /* 0.16.9: 바쁨 표시 — 명령이든 자동 시간 진행(제출한 작업 안의 Python·R 실행)이든 0.7초 넘게 이어지면 상태 줄에 알리고, 끝나면 지운다.
     0.16.8 은 명령 실행만 봐서, 작업을 낸 뒤 자동 진행 중에 친 명령이 말없이 기다렸다. 첫 로딩 알림이 떠 있으면 그쪽이 먼저. */
  const BUSY_TEXT='작업 실행 중… 잠시 기다려 주세요';let busySince=0;
  setInterval(()=>{if(!busy){busySince=0;if(notice.startsWith(BUSY_TEXT))clearNotice();return;}if(!busySince)busySince=Date.now();if(loadTimer||Date.now()-busySince<700)return;
    setNotice(BUSY_TEXT+' ('+Math.round((Date.now()-busySince)/1000)+'초 지남'+(waiting.length||[...views.values()].some(v=>v.typeahead)?' · 그동안 입력한 명령은 끝나면 이어서 실행됩니다':'')+')');clearTimeout(noticeTimer);},250);
  function save(){try{localStorage.setItem(KEY,JSON.stringify(progress));}catch(e){setNotice('저장소를 쓸 수 없어 이 탭에서만 진도를 기억합니다.');}}
  const current=()=>missions.find(m=>m.id===progress[curKey()])||missions[0];
  // 미션 완료 → missionComplete 사건, 모든 미션 완료 → courseComplete.
  function check(){
    if(simMode==='sandbox')return false;
    const m=current();if(!m||completed(m.id)||!engine.complete(m))return false;
    progress.done.push(m.id);progress.doneAt[m.id]=Date.now();
    engine.events.emit('missionComplete',{id:m.id,at:progress.doneAt[m.id]});
    let text=m.title+' 통과. 다음 미션을 선택하세요.';
    const doneKey=simMode==='story'?'courseDoneB':'courseDone';
    if(!progress[doneKey]&&missions.every(x=>completed(x.id))){progress[doneKey]=true;engine.events.emit('courseComplete',{at:Date.now()});text=m.title+' 통과. 모든 미션을 마쳤습니다.';}
    setNotice(text);save();return true;
  }
  function output(s){if(s){const log=logFor(engine.activeShell);log.push(H.clean(s));log.splice(0,Math.max(0,log.length-80));}viewFor()?.message(s);}
  function outputTo(shell,text){if(!text)return;const log=logFor(shell);log.push(H.clean(text));log.splice(0,Math.max(0,log.length-80));views.get(shell)?.message(text);}
  // 화면 초기화(미션 옮기기·진도 지우기·모드 바꾸기): 엔진이 새 셸을 만들므로 터미널 보기도 모두 새로 만든다.
  function resetScreen(){gen++;waiting.length=0;busy=null;delete mount.dataset.hpcBusy;for(const v of views.values())v.dispose();views.clear();logs.clear();nanos.clear();app.resetTabs();pane.close?.();}
  // 코스 B: 첫 단계이거나 앞 단계를 마친 단계만 연다.
  function unlocked(m){const i=STORY.indexOf(m);return i<=0||completed(STORY[i-1].id)||completed(m.id);}
  function move(id){const m=missions.find(x=>x.id===id);if(!m)return;
    if(simMode==='story'){
      if(!unlocked(m)){setNotice('앞 단계를 마치면 열립니다.');return;}
      const i=STORY.indexOf(m),prev=STORY[i-1];
      // 이어서: 지금 엔진이 바로 앞 단계에 있고 그 단계를 마쳤으면 상태를 그대로 가지고 간다.
      if(prev&&engine.mission===prev.id&&completed(prev.id)){progress[curKey()]=id;H.storyEnter(engine,id);setNotice(m.section+' '+m.title+' — 앞 단계의 상태를 그대로 이어 갑니다.');save();render();document.getElementById('hpc-sim-title')?.focus();return;}
    }
    progress[curKey()]=id;engine.moveMission(id);resetScreen();
    if(!prepare())setNotice('미션의 표준 시작 상태로 준비했습니다.');
    save();render();document.getElementById('hpc-sim-title')?.focus();}
  // 0.16.0: 시작 상태를 비동기로 준비하는 미션(코스 B 앞 단계 다시 실행, M3-3 미리 제출한 작업)은 준비가 끝날 때까지 「실행 중」으로 두고 알린다.
  // 미션 옮기기·연습 방식 바꾸기·진도 지우기·페이지 처음 열기가 모두 이것을 부른다. 준비 중이면 true.
  function prepare(){if(!engine.pending)return false;const pnd=engine.pending,g=gen;
    setNotice(simMode==='story'?'앞 단계들의 결과를 다시 만드는 중입니다(앞 단계 풀이를 실행, Python·R 포함이면 시간이 걸립니다)…':'미션 시작 상태를 준비하는 중입니다…');mount.dataset.hpcBusy='true';
    pnd.then(()=>{if(g!==gen)return;delete mount.dataset.hpcBusy;setNotice(simMode==='story'?'앞 단계 상태를 준비했습니다. 이 단계부터 이어서 합니다.':'미션의 표준 시작 상태로 준비했습니다.');render();},
      err=>{if(engine.pending===pnd)engine.pending=null;if(g!==gen)return;delete mount.dataset.hpcBusy;setNotice('시작 상태를 준비하지 못했습니다: '+(err&&err.message||err)+' — 다른 미션을 고르거나 새로고침하세요.');render();});
    return true;}
  function setMode(next,confirmed=false){if(next===simMode)return;if(!confirmed&&engine.log.length){H.ask(MODE_NAME[simMode]+'에서 만든 파일과 명령 기록이 지워집니다. 바꿀까요?').then(ok=>{if(ok)setMode(next,true);});return;}simMode=next;progress.mode=next;missions=next==='story'?STORY:GUIDED;engine.reset(startId());resetScreen();save();prepare();setNotice(next==='sandbox'?'자유 실습: 교재의 예제 파일(~/iris_lab, /scratch/user01/case01)과 공용 저장소가 준비되어 있습니다. Python·R은 module use ~/modulefiles → module load superfarm 뒤에 씁니다.':next==='story'?'코스 B · 실전: 신규 연구원 user01이 되어 7단계를 이어서 완주합니다. 앞 단계를 마치면 다음 단계가 열립니다.'+(runtime?'':' (이 브라우저·사이트에서는 진짜 실행을 쓸 수 없어 Python·R 단계는 안내만 나옵니다)'):'코스 A · 실습: 2·3·4장 명령을 독립 미션으로 연습합니다.');render();}
  const MODE_NAME=Object.freeze({guided:'코스 A · 실습',story:'코스 B · 실전',sandbox:'자유 실습'});
  const SOURCE=Object.freeze({terminal:'terminal',easyInput:'easy-input',button:'action-button'});
  const explainData=config.explain||{commands:{commands:{},operators:{}},scripts:{}};
  const pane=new H.ExplainPane({commands:explainData.commands,resolve:s=>String(s??''),shell:true,onLineViewed:()=>{}});
  // 명령 실행: 한 번에 한 줄. 실행 중에 들어온 줄은 끝난 뒤 차례로(시작한 탭에서).
  let busy=null,gen=0;const waiting=[];
  function command(s,source=SOURCE.terminal,action='',shell=null){
    const sh=shell||engine.activeShell;
    if(busy){waiting.push([s,source,action,sh]);return;}
    if(sh.connection!=='connected')return;const value=String(s).trim();if(!value)return;
    busy=sh;mount.dataset.hpcBusy='true';const g=gen,before=engine.prompt(sh);
 /* 실행 전 프롬프트: 실행한 줄은 이것으로 남긴다(cd 뒤의 새 프롬프트로 다시 그리지 않음) */
    engine.run(value,sh).then(out=>{if(g===gen)finish(value,out,source,action,sh,before);},e=>{if(g===gen)finish(value,'(연습 안내) 실행하지 못했습니다: '+(e&&e.message||e),source,action,sh,before);}).finally(()=>{if(g!==gen)return;busy=null;delete mount.dataset.hpcBusy;while(!busy&&waiting.length){const [s2,src2,act2,sh2]=waiting.shift();if(engine.shells.includes(sh2))command(s2,src2,act2,sh2);}if(!busy)for(const v of views.values())v.flushTail?.();});
  }
  function finish(value,result,source,action,sh,before){
    const log=logFor(sh),clear=sh.clearRequested;sh.clearRequested=false;
    if(clear){log.length=0;if(result)log.push(H.clean(result));}else{log.push((before||engine.prompt(sh))+value);if(result)log.push(H.clean(result));log.splice(0,Math.max(0,log.length-80));}
    views.get(sh)?.result(value,result,clear,before);
    pane.showCommand(value,null);
    check();render();
    if(sh!==engine.activeShell)return;
    const target=source===SOURCE.button&&action?[...mount.querySelectorAll('[data-hpc-action]')].find(x=>x.dataset.hpcAction===action):null;
    if(sh.editor)document.getElementById('hpc-sim-editor')?.focus();
    else if(sh.connection!=='connected')mount.querySelector('[data-hpc-state="closed"]')?.focus();
    else if(target)target.focus({preventScroll:true});
    else if(inputMode==='terminal'&&source!==SOURCE.easyInput)viewFor()?.focus();
    else document.getElementById('hpc-sim-command')?.focus({preventScroll:true});
  }
  // SFTP 받은 파일 → 이 컴퓨터에 저장(글자 파일만, .gz 묶음은 글자 목록으로).
  async function saveFile(x){
    try{if(x.kind==='png'&&x.url){const a=el('a','',{href:x.url,download:x.name});document.body.append(a);a.click();a.remove();setNotice(x.name+'을(를) 이 컴퓨터에 저장했습니다(브라우저 안에서 만든 그림).');return;}
      if(x.kind&&x.kind!=='text')throw Error('실행 파일·압축 묶음은 저장하지 않습니다(모의 파일).');
      const blob=new Blob([x.text??''],{type:'text/plain;charset=utf-8'}),url=URL.createObjectURL(blob);
      const a=el('a','',{href:url,download:x.name});document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);setNotice(x.name+'을(를) 이 컴퓨터에 저장했습니다(연습 파일).');
    }catch(e){setNotice(e.message);}
  }
  const app=new H.AppShell(engine,()=>{check();render();},output,{notice:t=>setNotice(t),save:saveFile,opened:shell=>{const v=views.get(shell);if(v){v.dispose();views.delete(shell);}logs.delete(shell);}});
  const nanos=new Map(); // 탭(shell)마다 편집 창 하나
  const desk=H.DeskView?new H.DeskView({onChange:()=>render(),onClosed:()=>document.querySelector('[data-hpc-desk-open]')?.focus()}):null;
  // 탭 하나(셸)의 작업 영역. AppShell.wrap이 그 셸을 활성으로 둔 채(withShell) 부른다. 나누기의 짝 탭은 id 뒤에 -pair.
  function contentFor(shell,isPair=false){
    const suffix=isPair?'-pair':'';
    const workspace=el('div',null,{class:'hpc-sim-workspace'});
    if(shell.connection!=='connected'){app.panel(workspace);return workspace;}
    const bar=el('div',null,{class:'hpc-term-bar'});add(workspace,bar);
    if(!suffix)add(bar,el('p','교육용 가상 환경 · 계정·노드·큐 값은 연습용 예시입니다.',{role:'note'}));
    const modeToggle=suffix?null:button(inputMode==='easy'?'터미널 모드로':'쉬운 입력 모드로',()=>{inputMode=inputMode==='easy'?'terminal':'easy';render();});
    if(modeToggle)add(bar,modeToggle);
    if(inputMode==='easy'&&!suffix){
      const out=el('pre',logFor(shell).join('\n'),{class:'hpc-sim-output',role:'log','aria-label':'명령 결과',tabindex:'0'});add(workspace,out);
      if(!shell.editor){const form=el('form',null,{class:'hpc-sim-cmdline'}),input=el('input',null,{id:'hpc-sim-command',type:'text',maxlength:2048,autocomplete:'off',autocapitalize:'off',spellcheck:'false'});add(form,el('label',engine.prompt(shell),{for:'hpc-sim-command'}),input,el('button','실행',{type:'submit'}));form.addEventListener('submit',e=>{e.preventDefault();const v=input.value;input.value='';command(v,SOURCE.easyInput,'',shell);});add(workspace,form);}
    }else if(!shell.editor){
      const helpId='hpc-sim-terminal-help'+suffix,help=el('p','터미널에서 나가려면 Esc 다음 Tab (이전 항목은 Esc 다음 Shift+Tab)',{id:helpId});
      if(window.Terminal&&H.TerminalView){
        let view=views.get(shell);
        bar.insertBefore(help,modeToggle);
        if(!view){const host=el('div',null,{class:'hpc-sim-terminal','aria-label':'모의 터미널','aria-describedby':helpId});add(workspace,host);
          // 터미널(xterm)은 요소가 화면에 붙은 뒤에 연다(붙기 전에 열면 Firefox가 글자 크기를 재지 못해 크기가 바뀔 때까지 아무것도 그리지 않음).
          Promise.resolve().then(()=>{if(!host.isConnected||views.has(shell)||!engine.shells.includes(shell))return;const v=new H.TerminalView(host,engine,x=>command(x,SOURCE.terminal,'',shell),text=>setNotice(text),shell);v.busy=()=>!!busy;v.onInterrupt=()=>engine.interrupt();views.set(shell,v);
            v.host.onfocusin=()=>{if(engine.activeShell!==shell){engine.select(shell);}};
            const log=logFor(shell);if(!log.length){const w=engine.welcome();log.push(w);v.message(w.replace(/\n$/,''));}else v.message(log.join('\n'));
            v.term.options.fontSize=app.font;v.scheduleFit();if(shell===engine.activeShell&&inputMode==='terminal'&&!document.querySelector('dialog[open]')&&(document.activeElement===document.body||!document.activeElement||mount.contains(document.activeElement)&&!document.activeElement.closest('.hpc-sim-layout aside,.hpc-sftp')))v.focus();});}
        else {add(workspace,view.host);view.scheduleFit();view.host.onfocusin=()=>{if(engine.activeShell!==shell){engine.select(shell);}};}
      }else add(workspace,el('p','터미널을 읽지 못했습니다. 쉬운 입력 모드를 선택하세요.'));
    }
    for(const [sh] of nanos)if(!sh.editor)nanos.delete(sh);
    if(shell.editor&&!suffix){let nano=nanos.get(shell);if(!nano||nano.path&&nano.path!==shell.editor){nano=new H.NanoView(engine,()=>{check();render();(document.getElementById('hpc-sim-command')||viewFor())?.focus?.();},shell);nanos.set(shell,nano);}add(workspace,nano.element());}
    if(!suffix&&!desk?.isOpen&&hasJobs())add(workspace,jobPanel(shell));
    return workspace;
  }
  // 작업 현황(3장 미션·자유 실습): 조회는 작업을 진행시키지 않는다. 「시간 경과」 단추(또는 sim-wait 명령)로 가상 시간을 보낸다.
  // 작업 현황이 필요한 경우: 자유 실습·코스 B·코스 A 3·4장. 0.16.1: 전체 화면에서는 오른쪽 「작업 현황」 창으로(화면 밖으로 밀려나지 않게).
  function hasJobs(){return simMode==='sandbox'||simMode==='story'||/^ch[34]$/.test(current()?.track||'');}
  function jobRows(){const rows=engine.cluster.jobs.slice(-8).map(j=>engine.cluster.jobId(j)+'  '+j.name+'  '+j.state+(j.exit!=null&&j.state==='F'?'  (Exit_status '+j.exit+')':''));return rows.length?rows.join('\n'):'제출한 작업이 없습니다.';}
  // 0.16.3: 가상 시간 저절로 흐르기 — 배치 작업이 대기·실행 중이거나 백그라운드 프로세스가 돌 때, 실제 1초에 가상 1분.
  // 명령 실행 중·시작 준비 중·대화형 작업 안(시간이 흐르면 작업 시간이 끝나 세션이 닫히므로)·탭이 숨겨졌을 때는 멈춘다. 그동안 들어온 명령은 차례를 기다린다.
  const AUTO_SEC=60,AUTO_MS=1000;let ticking=false;
  function autoNeeded(){if(window.HPCTrainingNoAutoTime||document.hidden||busy||ticking||engine.pending)return false;if(engine.shells.some(s=>s.job))return false;
    return engine.cluster.jobs.some(j=>!j.parent&&!j.interactive&&['Q','R','B'].includes(j.state))||engine.procs.some(p=>!p.preset&&p.state==='R'&&isFinite(p.end)&&engine.virtual<p.end);}
  setInterval(()=>{if(!autoNeeded())return;ticking=true;busy='tick';const g=gen;
    engine.advance(AUTO_SEC).catch(()=>{}).finally(()=>{ticking=false;if(busy==='tick')busy=null;if(g!==gen)return;
      mount.querySelectorAll('[data-hpc-jobs]').forEach(x=>{x.textContent=jobRows();});if(check())render();
      while(!busy&&waiting.length){const [s2,src2,act2,sh2]=waiting.shift();if(engine.shells.includes(sh2))command(s2,src2,act2,sh2);}if(!busy)for(const v of views.values())v.flushTail?.();});},AUTO_MS);
  function jobPanel(shell){
    const box=el('section',null,{'aria-label':'작업 현황',class:'hpc-job-panel'});add(box,el('h3','작업 현황 (가상 시간)'),el('p','작업이 대기·실행 중이면 가상 시간이 실제 1초에 1분씩 저절로 흘러 대기(Q) → 실행(R) → 끝남(F)으로 바뀌고(작업 배열의 부모는 하위 작업이 시작되면 B), 끝나면 출력·오류 파일이 생깁니다. 이 표는 지금 시각의 상태라, 조금 전에 친 qstat 결과와 다를 수 있습니다. 「시간 경과」 단추나 sim-wait 명령으로 더 빨리 넘길 수 있습니다(대화형 작업 안에서는 저절로 흐르지 않음).'));
    [['qstat -u user01','job:status'],['qstat -x -u user01','job:history'],['apstat -u user01','job:apstat']].forEach(([c,a])=>add(box,button(c,()=>command(c,SOURCE.button,a,shell),{'data-hpc-action':a})));
    add(box,button('시간 경과 (+1분)',()=>command('sim-wait 1',SOURCE.button,'job:wait',shell),{'data-hpc-action':'job:wait'}),button('시간 경과 (+10분)',()=>command('sim-wait 10',SOURCE.button,'job:wait10',shell),{'data-hpc-action':'job:wait10'}));
    add(box,el('pre',jobRows(),{'aria-label':'작업 목록','data-hpc-jobs':'true'}));
    return box;
  }
  function modeSwitch(){
    const group=el('div',null,{class:'hpc-mode',role:'group','aria-label':'연습 방식'});
    add(group,button('코스 A · 실습',()=>setMode('guided'),{'aria-pressed':String(simMode==='guided'),'data-hpc-mode':'guided'}),STORY.length?button('코스 B · 실전',()=>setMode('story'),{'aria-pressed':String(simMode==='story'),'data-hpc-mode':'story'}):null,button('자유 실습',()=>setMode('sandbox'),{'aria-pressed':String(simMode==='sandbox'),'data-hpc-mode':'sandbox'}));
    return group;
  }
  function pick(cmd){
    if(engine.activeShell.connection!=='connected'){setNotice('세션이 끝났습니다. 다시 접속하세요.');return;}
    if(inputMode==='easy'){const input=document.getElementById('hpc-sim-command');if(input){input.value=cmd;input.focus();}}
    else{const v=viewFor();if(v){v.prefill(cmd);v.focus();}}
    setNotice('명령을 입력 줄에 넣었습니다. Enter로 실행합니다.');
  }
  // 자유 실습 도구: 교재 2.6·3.6 명령 모음에서 고르면 입력 줄에 넣는다(실행은 Enter).
  const QUICK=Object.freeze([
    ['2장 리눅스 CLI',['pwd','ls -la','cd /scratch/user01','tail -n 3 sim.log','grep -n "ERROR" sim.log','find . -name "*.out"','chmod +x ~/run.sh','tar -czvf results.tar.gz ./results/','cat sim.log | grep "Step" | tail -n 2','export OMP_NUM_THREADS=4','python3 ~/prep.py > prep.log 2>&1 &','ps -u user01 -f','module avail','module load gcc/12.2.0 openmpi/4.1.5']],
    ['3장 PBS·ALPS',['cd /scratch/user01/case01','qsub job_basic.pbs','qstat -u user01','qstat -q','qsub job_array.pbs','qstat -t','qsub -I -q debug -l select=1:ncpus=64 -l walltime=00:20:00','apstat -u user01','qdel 128450','sim-wait 10']],
    ['4장 Python·R (진짜 실행)',['module use ~/modulefiles','module load superfarm','which python3 Rscript','ls -lh /data/shared/datasets/iris_large/','head -n 4 /data/shared/datasets/iris_large/iris_part_01.csv','cd ~/iris_lab','python3 iris_analysis.py','Rscript iris_analysis.R /data/shared/datasets/iris_large/iris_part_01.csv /scratch/user01/iris_out','qsub job_iris.pbs','ls -lh /scratch/user01/iris_out/']]]);
  function sandboxTools(){const box=el('div',null,{class:'hpc-sandbox-tools'});add(box,el('p','교재 2·3·4장의 예제 파일(~, /scratch/user01/case01, ~/iris_lab)과 공용 저장소(/data/shared/datasets/iris_large)가 준비되어 있습니다. Python·R은 module use ~/modulefiles → module load superfarm 뒤에 브라우저 안에서 실제로 실행됩니다. 명령을 고르면 입력 줄에 들어가고 Enter로 실행합니다. 목록은 터미널에서 help.'));
    QUICK.forEach(([title,list])=>{const sec=el('section',null,{'aria-label':title});add(sec,el('h3',title));const ul=el('ul',null,{class:'hpc-sandbox-quick'});list.forEach(c=>{const li=el('li');add(li,button(c,()=>pick(c),{'data-hpc-quick':c}));add(ul,li);});add(sec,ul);add(box,sec);});
    return box;}
  function progressLine(){const count=missions.filter(m=>completed(m.id)).length;return el('p',count===missions.length?'모든 미션 완료 (수료증·실제 사용 기록 없음)':'진도 '+count+' / '+missions.length,{id:'hpc-sim-progress'});}
  // 0.14.1: 2장 / 3장 / 종합 세 묶음(종합이 3장 안에 든 것처럼 보이지 않게). 묶음마다 제목 + 목록.
  function missionButtons(parent,onPick=move){(simMode==='story'?[['통합 스토리 7단계',()=>true]]:[['2장 리눅스 CLI',m=>m.track==='ch2'],['3장 PBS·ALPS',m=>m.track==='ch3'],['4장 Python·R (Iris)',m=>m.track==='ch4']]).forEach(([title,pick])=>{const list=missions.filter(pick);if(!list.length)return;const g=el('div',null,{class:'hpc-sim-mgroup',role:'group','aria-label':title});add(g,el('h3',title));list.forEach(m=>{const locked=simMode==='story'&&!unlocked(m);const label=m.section+' '+m.title+(completed(m.id)?' ✓':locked?' (잠김)':'');const btn=button(label,()=>onPick(m.id),{'data-hpc-mission':m.id,'aria-current':m.id===progress[curKey()]&&simMode!=='sandbox'?'step':'false'});if(locked){btn.disabled=true;btn.title='앞 단계를 마치면 열립니다';}add(g,btn);});add(parent,g);});}
  // 0.14.1: 진도 지우기·모두 지우기는 미션 목록과 떨어진 「기록」 칸에.
  function recordBox(sandbox){const r=el('div',null,{class:'hpc-sim-records',role:'group','aria-label':'연습 기록'});add(r,el('h3','연습 기록'));if(!sandbox)add(r,resetButton());add(r,clearAllButton());return r;}
  // 0.14.1: 미션과 진도 칸(페이지 왼쪽 열·전체 화면 왼쪽 열 공용).
  function missionRail(onPick){const box=el('div',null,{class:'hpc-sim-rail'});if(simMode==='sandbox'){add(box,el('h2','자유 실습 도구'),sandboxTools(),recordBox(true));return box;}add(box,el('h2','미션과 진도'),progressLine());missionButtons(box,onPick);add(box,recordBox(false));return box;}
  function hintBox(m){if(!m.hint)return null;const hint=el('details',null,{class:'hpc-sim-hint'});const list=el('ol',null,{class:'hpc-sim-hint-steps'});for(const part of String(m.hint).split(/\s*→\s*/))if(part)add(list,el('li',part));add(hint,el('summary','힌트 보기 (명령 순서)'),list);const box=el('div',null,{class:'hpc-sim-hintbox'});add(box,hint,el('p','터미널에 hint 를 입력하면 현재 단계 힌트를 바로 볼 수 있습니다.',{class:'hpc-sim-hint-tip'}));return box;}
  function checklist(m){const list=el('ul',null,{class:'hpc-desk-checklist','aria-label':'할 일'});for(const s of m.steps){const done=engine.check(m,s.id),li=el('li',null,{'data-hpc-check':s.id,'data-done':String(done)});add(li,el('span',done?'☑':'☐',{'aria-hidden':'true'}),el('span',s.label),el('span',done?' 완료':' 남음',{class:'hpc-training-sr'}));add(list,li);}return list;}
  function missionBrief(m){const box=el('section',null,{class:'hpc-sim-brief','aria-label':'미션 할 일'});
    if(m.banner&&!completed(m.id))add(box,el('p','⚠ '+m.banner,{class:'hpc-story-banner',role:'alert'}));
    if(m.message){const q=el('blockquote',null,{class:'hpc-story-msg'});add(q,el('p','동료 연구원',{class:'hpc-story-from'}),el('p','“'+m.message+'”'));add(box,q);}
    add(box,el('p',m.goal,{class:'hpc-desk-goal'}));
    if(completed(m.id)&&!engine.complete(m))add(box,el('p','이전에 완료한 '+(simMode==='story'?'단계':'미션')+'입니다. 아래 표시는 지금 다시 푸는 상태입니다(진도는 그대로 남아 있습니다).',{class:'hpc-desk-redo'}));
    add(box,checklist(m),hintBox(m));
    if(completed(m.id)){const next=simMode==='story'?missions[missions.indexOf(m)+1]:missions.find(x=>!completed(x.id));add(box,el('p',m.title+' 통과',{class:'hpc-desk-pass'}));if(next)add(box,button(simMode==='story'?'다음 단계 → '+next.section:'다음 미션 →',()=>move(next.id),{'data-hpc-next':next.id,class:'hpc-btn-primary'}));}
    return box;}
  // 「연습 기록 모두 지우기」: 진도·글자 크기를 이 브라우저에서 모두 지운다(공용 PC용).
  function clearAllButton(){return button('연습 기록 모두 지우기',()=>{H.ask('진도와 글자 크기 설정을 이 브라우저에서 모두 지울까요? 되돌릴 수 없습니다.').then(ok=>{if(!ok)return;progress=fresh();simMode='guided';missions=GUIDED;try{localStorage.removeItem(KEY);}catch(e){}app.clearStored();engine.reset(progress.current);resetScreen();setNotice('연습 기록을 모두 지웠습니다.');render();});});}
  function resetButton(){return button('진도 지우기',()=>{const go=()=>{const keep=simMode==='story'?'story':'guided';progress=fresh();simMode=keep;progress.mode=keep;missions=keep==='story'?STORY:GUIDED;try{localStorage.removeItem(KEY);}catch(e){}engine.reset(startId());resetScreen();setNotice('진도와 현재 연습 화면을 지웠습니다.');prepare();render();};if(progress.done.length)H.ask('저장된 진도를 모두 지울까요? 되돌릴 수 없습니다.').then(ok=>{if(ok)go();});else go();});}
  function deskButton(){if(!desk)return null;const x=button('전체 화면',()=>desk.enter(true),{'data-hpc-desk-open':'true',class:'hpc-desk-open','aria-haspopup':'dialog'});x.prepend(H.uiIcon('expand'));return x;}
  // 「전체 화면」 바탕화면: 맨 왼쪽 미션과 진도 칸 + SSH 창 · 할 일 메모 · 연습장 안내. 시작 메뉴 = 연습 방식·진도·미션 목록·진도 지우기.
  function renderDesk(m){
    for(const c of [...mount.children])if(c!==desk.root)c.remove();if(desk.root.parentElement!==mount)add(mount,desk.root);
    const ssh=[app.wrap(contentFor,notice)];
    for(const v of views.values()){v.term.options.fontSize=app.font;v.scheduleFit();}
    ssh.push(pane.host);
    const memo=simMode==='sandbox'?[sandboxTools()]:[el('h3',m.section+' '+m.title,{id:'hpc-sim-title',tabindex:'-1'}),missionBrief(m)];
    const guide=[el('p','이 연습장은 슈퍼컴퓨터 로그인 노드(login01)에 이미 접속한 상태를 흉내 냅니다. 계정(user01)·주소(hpc.example.ac.kr)·노드(64코어·256GB)·큐(debug·normal·long)는 사용 교육 3장과 같은 교육용 가상값입니다.'),el('p','작업(qsub)은 가상 시간으로 진행합니다. 「시간 경과」 단추나 sim-wait 명령을 쓰세요.'),el('p','파일 올리기·내려받기는 SSH 창 왼쪽의 SFTP 칸에서 합니다. 실제 비밀번호·연구 자료는 입력하지 마세요.')];
    const start=[modeSwitch(),progressLine()];if(simMode!=='sandbox'){const box=el('div',null,{class:'hpc-desk-missions'});missionButtons(box,id=>{desk.startOpen=false;move(id);});start.push(box);}start.push(resetButton(),clearAllButton());
    const rail=el('aside',null,{class:'hpc-desk-rail','aria-label':simMode==='sandbox'?'자유 실습 도구':'미션과 진도'});add(rail,modeSwitch());if(simMode!=='sandbox')rail.append(missionRail());else add(rail,el('h2','자유 실습'),recordBox(true));
    desk.draw({windows:[{id:'ssh',title:'SSH 접속 프로그램',icon:'terminal',body:ssh},...(hasJobs()?[{id:'jobs',title:'작업 현황',icon:'monitor',body:[jobPanel(engine.activeShell)]}]:[]),{id:'memo',title:simMode==='sandbox'?'자유 실습 메모':'할 일 메모',icon:'note',body:memo},{id:'guide',title:'연습장 안내',icon:'letter',body:guide}],start,tray:[],rail});
  }
  // 0.14.1: 테마 왼쪽 메뉴(#lnb)가 있으면 미션과 진도 칸을 그 아래(.hpc-sim-lnb)에 둔다. 없으면 예전처럼 연습 화면 왼쪽 열.
  const lnbHost=document.getElementById('lnb');let lnbSlot=null;
  if(lnbHost){lnbSlot=el('div',null,{class:'hpc-sim-lnb hpc-sim-root'});lnbHost.append(lnbSlot);}
  function render(){
    const focused=document.activeElement;const focusKey=focused?.getAttribute('data-hpc-mission');
    const m=current();
    if(desk?.isOpen){lnbSlot?.replaceChildren();renderDesk(m);}
    else{
      mount.replaceChildren();
      const layout=el('div',null,{class:'hpc-sim-layout'+(simMode==='sandbox'?' is-sandbox':'')+(lnbSlot?' is-lnb':'')}),aside=el('aside',null,{'aria-label':simMode==='sandbox'?'자유 실습 도구':'미션과 진도'}),main=el('div',null,{class:'hpc-sim-main'});
      add(mount,layout);
      // 자유 실습의 명령 모음은 좁은 왼쪽 메뉴 대신 연습 화면 위(넓은 칸)에 둔다.
      if(lnbSlot&&simMode==='sandbox'){const r=el('div',null,{class:'hpc-sim-rail'});add(r,el('h2','자유 실습'),el('p','명령 모음은 실습 프로그램 아래에 있습니다.'),recordBox(true));aside.append(r);}else aside.append(missionRail());
      if(lnbSlot){lnbSlot.replaceChildren(aside);add(layout,main);}else add(layout,aside,main);
      const top=el('div',null,{class:'hpc-sim-top'});add(top,modeSwitch(),deskButton());add(main,top);
      add(main,el('h2',simMode==='sandbox'?'자유 실습':m.section+' '+m.title,{id:'hpc-sim-title',tabindex:'-1'}));
      if(simMode!=='sandbox')add(main,missionBrief(m));
      main.append(app.wrap(contentFor,notice));
      // 0.16.2: 자유 실습 명령 모음은 실습 프로그램(SSH 창) 바로 아래.
      if(simMode==='sandbox'&&lnbSlot)add(main,sandboxTools());
      for(const v of views.values()){v.term.options.fontSize=app.font;v.scheduleFit();}
      add(main,pane.host);
    }
    if(focusKey)[...mount.querySelectorAll('[data-hpc-mission]'),...(lnbSlot?lnbSlot.querySelectorAll('[data-hpc-mission]'):[])].find(x=>x.getAttribute('data-hpc-mission')===focusKey)?.focus({preventScroll:true});
    else if(focused&&focused.isConnected&&pane.host.contains(focused)&&document.activeElement!==focused)focused.focus({preventScroll:true});
    else if(focused&&!focused.isConnected&&(!document.activeElement||document.activeElement===document.body))H.findAgain?.(focused)?.focus({preventScroll:true});
  }
  // 다른 탭에서 진도가 바뀌면 완료 표시만 받아들이고, 이 탭의 미션·파일은 그대로 둔다. 다른 탭이 진도를 지웠으면 처음 상태로.
  /* 0.16.6: 연습 파일은 이 탭에만 있다 — 편집 창이 열려 있거나 자유 실습에서 편집기로 저장한 파일이 있으면 새로고침·닫기 전에 브라우저가 한 번 묻게 한다. */
  window.addEventListener('beforeunload',ev=>{if(!engine.shells.some(s=>s.editor)&&!(simMode==='sandbox'&&engine.edits&&engine.edits.length))return;ev.preventDefault();ev.returnValue='';});
  window.addEventListener('storage',e=>{if(e.key!==KEY)return;
    if(e.newValue){const mine=progress.current,mineA=progress.currentB,mode=progress.mode;restore(e.newValue);progress.current=mine;progress.currentB=mineA;progress.mode=mode;setNotice('다른 탭에서 진도가 바뀌었습니다. 완료 표시만 반영했습니다.');render();return;}
    progress=fresh();simMode='guided';missions=GUIDED;engine.reset(progress.current);resetScreen();setNotice('다른 탭에서 진도를 지웠습니다. 처음 상태로 돌아갑니다.');render();});
  // 시험 신호(EXAM-SIGNAL.md): 스냅숏과 제출 자리. 서버로 보내지 않는다(grading.submit 기본값).
  H.simulator={...(simRoot?.dataset.testHooks==='true'?{engine,app,views}:{}),snapshot:()=>engine.snapshot(progress),examSubmit:()=>{const snap=engine.snapshot(progress);engine.events.emit('examSubmit',snap);return H.grading?.submit(snap);}};
  desk?.restore();
  save();render();prepare();
  (window.requestIdleCallback||(f=>setTimeout(f,1500)))(()=>engine.ensureBash().catch(e=>setNotice('셸을 준비하지 못했습니다: '+e.message+' (새로고침해 보세요)')));
  simRoot?.querySelector('.hpc-sim-fallback')?.setAttribute('hidden','');
  // S1.5(0.6.1): 사용 모의는 데스크톱 전용. 폭 1024px 미만이거나 주 입력이 터치이면 연습 화면은 숨기고 안내만 보인다.
  {const wideQ=matchMedia('(min-width:1024px)'),touchQ=matchMedia('(hover:none) and (pointer:coarse)');
   const gate=el('div',null,{class:'hpc-sim-desktop-only',role:'note','data-hpc-desktop-only':'true'});
   add(gate,el('p','사용 모의는 PC(데스크톱) 브라우저에서 이용하세요.',{class:'hpc-sim-desktop-only__title'}),el('p','화면 폭이 1024px 이상인 PC에서 열립니다. 창이 좁다면 창을 넓혀 주세요. 휴대폰·태블릿에서는 「사용 교육」 페이지에서 교육자료를 읽을 수 있습니다.'));
   if(config.trainingUrl)add(gate,el('p',null).appendChild(el('a','사용 교육 페이지로 가기',{href:config.trainingUrl})).parentNode);
   mount.before(gate);
   const apply=()=>{const ok=wideQ.matches&&!touchQ.matches;const was=!mount.hidden;mount.hidden=!ok;gate.hidden=ok;if(lnbSlot)lnbSlot.hidden=!ok;if(!ok&&desk?.isOpen)desk.leave();if(ok&&!was)render();};
   for(const q of [wideQ,touchQ])q.addEventListener?.('change',apply);apply();}
})();
