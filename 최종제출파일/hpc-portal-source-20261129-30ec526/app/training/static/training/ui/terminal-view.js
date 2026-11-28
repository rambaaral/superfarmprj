(function(global){
  'use strict';
  const width=ch=>{const n=ch.codePointAt(0);if(/\p{Mark}/u.test(ch)||n===0x200d||n===0xfe0f)return 0;return n>=0x1100&&(n<=0x115f||n===0x2329||n===0x232a||(n>=0x2e80&&n<=0xa4cf)||(n>=0xac00&&n<=0xd7a3)||(n>=0xf900&&n<=0xfaff)||(n>=0xfe10&&n<=0xfe6f)||(n>=0xff00&&n<=0xff60)||(n>=0xffe0&&n<=0xffe6)||n>=0x1f300)?2:1;};
  class TerminalView {
    constructor(host,engine,command,announce,shell=engine.defaultShell){
      this.host=host;this.engine=engine;this.shell=shell;this.command=command;this.announce=announce;
      this.buffer=[];this.cursor=0;this.row=0;this.historyIndex=0;this.escape='';this.escapeArmed=false;this.tabKey=null;this.pasteWarned=false;this.disposed=false;
      this.term=new global.Terminal({cols:60,rows:12,fontFamily:'Consolas,"D2Coding","Cascadia Mono","Menlo","DejaVu Sans Mono","Liberation Mono",monospace',lineHeight:1.25,screenReaderMode:true,convertEol:true,scrollback:100,allowProposedApi:false,linkHandler:{activate:()=>{}},theme:{background:'#122b42',foreground:'#edf5ff'}});
      this.fit=new global.FitAddon.FitAddon();this.term.loadAddon(this.fit);this.term.open(host);
      this.term.textarea.setAttribute('aria-label','연습 터미널 명령 입력');this.term.textarea.setAttribute('aria-describedby','hpc-sim-terminal-help');
      this.dataVersion=0;this.dataSubscription=this.term.onData(data=>{this.dataVersion++;this.input(data);});
      this.term.attachCustomKeyEventHandler(event=>this.key(event));
      // xterm onData가 먼저 처리한 입력은 다시 넣지 않습니다. 직접 입력 경로도 지원합니다.
      const fallback=(value,version)=>setTimeout(()=>{if(!this.disposed&&value&&this.dataVersion===version){this.input(value);this.term.textarea.value='';}},0);
      this.onInput=e=>{if(!e.isComposing&&e.inputType==='insertText'&&e.data){e.stopImmediatePropagation();if(!(this.keyInput!==null&&this.keyInput!==undefined&&this.dataVersion>this.keyInput))this.input(e.data);this.keyInput=null;this.term.textarea.value='';}};
      this.onCompositionStart=()=>{this.compositionVersion=this.dataVersion;};
      this.onComposition=e=>{this.tabKey=null;fallback(e.data,this.compositionVersion??this.dataVersion);};
      this.term.textarea.addEventListener('input',this.onInput,true);
      this.term.textarea.addEventListener('compositionstart',this.onCompositionStart);
      this.term.textarea.addEventListener('compositionend',this.onComposition);
      this.onPaste=e=>{e.preventDefault();e.stopPropagation();this.input(e.clipboardData.getData('text/plain'));};host.addEventListener('paste',this.onPaste,true);
      this.onSelect=()=>this.copy();host.addEventListener('pointerup',this.onSelect);
      this.onClick=()=>this.focus();host.addEventListener('click',this.onClick);
      this.resize=new ResizeObserver(()=>this.scheduleFit());this.resize.observe(host);this.redraw();this.scheduleFit();
    }
    prompt(){return this.engine.prompt(this.shell);} // 0.14.0(D039): 교재와 같은 [user01@login01 ~]$ 꼴(엔진이 만듦)
    position(text){let cells=0;for(const ch of text){const w=width(ch);if(w===2&&cells%this.term.cols===this.term.cols-1)cells++;cells+=w;}return {row:Math.floor(cells/this.term.cols),col:cells%this.term.cols};}
    erase(){this.term.write('\r'+(this.row?'\x1b['+this.row+'A':'')+'\x1b[J');this.row=0;}
    redraw(prompt=this.prompt()){this.erase();const full=prompt+this.buffer.join(''),end=this.position(full),target=this.position(prompt+this.buffer.slice(0,this.cursor).join(''));this.term.write(full+' '+'\r'+(end.row>target.row?'\x1b['+(end.row-target.row)+'A':'')+(target.col?'\x1b['+target.col+'C':''));this.row=target.row;}
    insert(value){const safe=Array.from(global.HPCTraining.clean(value)).slice(0,TerminalView.LINE_LIMIT-this.buffer.length);this.buffer.splice(this.cursor,0,...safe);this.cursor+=safe.length;}
    reset(){this.buffer=[];this.cursor=0;this.historyIndex=this.shell.history.length;this.escape='';this.tabKey=null;this.term.reset();this.row=0;this.redraw();}
    message(text){if(!text)return;this.erase();this.term.write(global.HPCTraining.clean(text)+'\r\n');this.redraw();}
    result(value,text,clear,before){this.buffer=Array.from(value);this.cursor=this.buffer.length;this.redraw(before||this.prompt());this.term.write('\r\n');this.row=0;this.buffer=[];this.cursor=0;this.historyIndex=this.shell.history.length;if(clear)this.term.write('\x1b[2J\x1b[H\x1b[3J');if(text)this.term.write(global.HPCTraining.clean(text)+'\r\n');this.redraw();}
    // 자유 실습 조합 고르기: 명령을 입력 줄에 넣기만 하고 실행하지 않는다.
    prefill(text){this.buffer=Array.from(global.HPCTraining.clean(text)).slice(0,TerminalView.LINE_LIMIT);this.cursor=this.buffer.length;this.tabKey=null;this.redraw();}
    focus(){if(this.host.isConnected&&!this.host.hidden&&this.host.getClientRects().length)this.term.focus();}
    scheduleFit(){if(this.pending||this.disposed)return;this.pending=true;requestAnimationFrame(()=>{this.pending=false;if(this.disposed||!this.host.isConnected||!this.host.getClientRects().length)return;const w=this.host.clientWidth,h=this.host.clientHeight;if(w&&h&&(w!==this.lastWidth||h!==this.lastHeight)){this.lastWidth=w;this.lastHeight=h;this.erase();this.fit.fit();this.engine.pageRows=this.term.rows;this.redraw();}});}
    async copy(){const text=this.term.getSelection();if(text)try{await navigator.clipboard.writeText(text);}catch(_){} }
    key(e){
      if(e.type!=='keydown')return true;this.keyInput=e.key.length===1&&!e.ctrlKey&&!e.altKey&&!e.metaKey?this.dataVersion:null;
      if(e.ctrlKey&&e.shiftKey&&e.key.toUpperCase()==='C'){e.preventDefault();this.copy();return false;} /* 운41(0.6.0): Ctrl+Shift+V는 브라우저 붙여넣기 사건(onPaste)으로 — 클립보드 권한을 묻지 않음 */
      if(e.ctrlKey&&!e.altKey&&e.key.toUpperCase()==='V')return false; /* 0.6.1: Ctrl+V·Ctrl+Shift+V는 터미널(xterm)이 ^V로 바꾸지 않게 넘겨 브라우저 붙여넣기 사건(onPaste)으로 받는다 — 0.6.0까지 Ctrl+V가 붙여넣지 못하던 결함 */
      if(e.ctrlKey&&e.key.toLowerCase()==='c'&&this.term.hasSelection())return false;
      if(e.key==='Escape')this.announce('터미널에서 나갈 준비: Tab=다음 항목, Shift+Tab=이전 항목');
      if(e.key==='Escape'){this.escapeArmed=true;this.escape='';return false;}
      if(this.escapeArmed&&e.key==='Shift')return false;
      if(this.escapeArmed&&e.key==='Tab'){
        this.escapeArmed=false;e.preventDefault();const stops=[...document.querySelectorAll('a[href],button,input,textarea,select,[tabindex]')].filter(x=>!x.disabled&&x.tabIndex>=0&&x.getClientRects().length&&!x.closest('[inert]'));const step=e.shiftKey?-1:1;
        for(let i=stops.indexOf(this.term.textarea)+step;i>=0&&i<stops.length;i+=step)if(!this.host.contains(stops[i])){stops[i].focus();break;}return false;
      }
      this.escapeArmed=false;return true;
    }
    sequence(s){
      if(/\x1b(?:\[|O)D$/.test(s))this.cursor=Math.max(0,this.cursor-1);
      else if(/\x1b(?:\[|O)C$/.test(s))this.cursor=Math.min(this.buffer.length,this.cursor+1);
      else if(/\x1b(?:\[|O)H$|\x1b\[(1|7)~$/.test(s))this.cursor=0;
      else if(/\x1b(?:\[|O)F$|\x1b\[(4|8)~$/.test(s))this.cursor=this.buffer.length;
      else if(s==='\x1b[3~')this.buffer.splice(this.cursor,1);
      else if(/\x1b(?:\[|O)[AB]$/.test(s)){if(this.historyIndex===this.shell.history.length)this.draft=this.buffer.join('');this.historyIndex=Math.max(0,Math.min(this.shell.history.length,this.historyIndex+(s.endsWith('A')?-1:1)));this.buffer=Array.from(this.shell.history[this.historyIndex]||this.draft||'');this.cursor=this.buffer.length;}
    }
    complete(){
      const before=this.buffer.slice(0,this.cursor).join(''),match=before.match(/(?:^|\s)([^\s]*)$/);if(!match)return;
      const token=match[1],command=before.trimStart().split(/\s/)[0],isCommand=!before.trimStart().includes(' '),slash=token.lastIndexOf('/'),base=slash<0?'':token.slice(0,slash+1),prefix=token.slice(slash+1);let candidates;
      if(isCommand)candidates=global.HPCTraining.Engine.COMMANDS.filter(x=>x.startsWith(token)).sort();
      else {const dir=this.shell.path(base||'.'),head=dir==='/'?'/':dir+'/';candidates=[...this.engine.dirs,...Object.keys(this.engine.files)].filter(p=>p!==dir&&p.startsWith(head)&&!p.slice(head.length).includes('/')&&(command!=='cd'||this.engine.dirs.has(p))).map(p=>({name:p.slice(head.length),folder:this.engine.dirs.has(p)})).filter(x=>x.name.startsWith(prefix)&&(prefix.startsWith('.')||!x.name.startsWith('.'))).sort((a,b)=>Number(b.folder)-Number(a.folder)||a.name.localeCompare(b.name)).map(x=>base+x.name+(x.folder?'/':''));}
      candidates=[...new Set(candidates)];if(!candidates.length)return;
      const key=before;if(this.tabKey===key&&candidates.length>1){this.message(candidates.join('  '));return;}
      let common=candidates[0];for(const value of candidates)while(!value.startsWith(common))common=common.slice(0,-1);
      this.insert((candidates.length===1?candidates[0]+(candidates[0].endsWith('/')?'':' '):common).slice(token.length));this.tabKey=this.buffer.slice(0,this.cursor).join('');
    }
    // 여러 줄 붙여넣기 상태 규칙(실제 bash의 고전 방식 = bracketed paste 꺼짐, 글자를 키 입력처럼 받음):
    // - 줄바꿈으로 끝나는 줄만 "완성된 줄"이다. 최대 PASTE_LIMIT줄까지 차례로 실행한다.
    // - 첫 완성 줄 = 커서 앞 입력(prefix) + 첫 줄 + 커서 뒤 입력(suffix). 첫 줄이 빈 줄이어도 prefix+suffix가 있으면 실행한다.
    // - 줄바꿈 없는 마지막 조각은 실행하지 않고 빈 입력 줄에 넣는다(커서는 그 끝). suffix는 첫 줄에 쓰였으므로 다시 넣지 않는다.
    // - 줄바꿈 없는 한 줄 붙여넣기는 여기로 오지 않고 input()에서 커서 위치에 끼워 넣는다.
    // - 한도를 넘으면 나머지 줄과 마지막 조각은 버리고 알린다. 실행 중 연결이 끊기거나 편집기가 열리면 멈추고 입력 줄을 비운다.
    // 실제 bash와 일부러 다른 점:
    // - 붙여넣은 Tab·제어 문자는 지운다(readline은 Tab으로 자동 완성을 한다).
    // - 붙여넣기 중 편집기가 열리거나 연결이 끊기면 남은 줄은 버린다(실제로는 그 프로그램의 입력으로 들어간다).
    // - 안내는 실행 전에 알린다(실행 뒤 화면 갱신이 상태 표시줄과 실행 중 생긴 안내를 다시 그리도록).
    // - 시작할 때 Esc 대기·이스케이프 열·Tab 상태를 비운다. 빈 줄은 빈 Enter처럼 빈 프롬프트만 남기고, 각 줄은 LINE_LIMIT자로 자른다.
    // - 붙여넣은 글자의 CSI·SS3·OSC 제어 열은 지운다.
    pasteLines(data,confirmed=false){
      const LIMIT=TerminalView.PASTE_LIMIT,MAX=TerminalView.LINE_LIMIT,strip=s=>s.replace(/\x1b(?:\[[0-?]*[ -/]*[@-~]|O.|\][^\x07\x1b]*(?:\x07|\x1b\\|$))/g,'');
      // 운16(0.6.1): 줄바꿈이 있어 명령으로 실행될 줄이 있으면 실행 전에 확인(화면 안 확인 창). 취소하면 아무것도 실행하지 않는다.
      if(!confirmed){const run=data.replace(/\r\n?/g,'\n').split('\n').slice(0,-1).slice(0,LIMIT).filter(x=>strip(x).trim()).length;if(run>0&&global.HPCTraining.ask){global.HPCTraining.ask('붙여넣은 내용에 줄바꿈이 있어 '+run+'줄이 명령으로 실행됩니다. 실제 서버에서는 확인 없이 바로 실행될 수 있습니다. 실행할까요?',{title:'붙여넣기 확인',ok:'실행',returnTo:this.term.textarea}).then(ok=>{if(this.disposed)return;if(ok)this.pasteLines(data,true);else{this.announce('붙여넣기를 취소했습니다. 실행한 줄이 없습니다.');this.focus();}});return;}}
      this.escape='';this.escapeArmed=false;this.tabKey=null;
      const lines=data.replace(/\r\n?/g,'\n').split('\n'),tail=lines.pop(),total=lines.length+(tail?1:0),over=lines.length>LIMIT;
      const prefix=this.buffer.slice(0,this.cursor).join(''),suffix=this.buffer.slice(this.cursor).join('');this.buffer=[];this.cursor=0;
      const notes=[];if(!this.pasteWarned){this.pasteWarned=true;notes.push('실제 서버에서는 붙여넣은 줄이 바로 실행될 수 있습니다');}
      if(over)notes.push('붙여넣은 '+total+'줄 중 처음 '+LIMIT+'줄만 실행했습니다');
      if(notes.length)this.announce(notes.join('. '));
      const live=()=>this.engine.connection==='connected'&&!this.shell.editor;
      for(const [i,line] of lines.slice(0,LIMIT).entries()){
        if(!live())break;const body=global.HPCTraining.clean(strip(line)),value=Array.from(i===0?prefix+body+suffix:body).slice(0,MAX).join('');
        if(value.trim())this.command(value);else this.result('','',false);
      }
      if(!live())return;
      if(!over&&tail){if(this.busy&&this.busy())this.pendingTail=strip(tail);else this.insert(strip(tail));} /* S3: 앞 줄이 셸 문법으로 실행 중이면 마지막 조각은 끝난 뒤에 넣는다 */
      this.redraw();
    }
    // 이스케이프 열: ESC 뒤 [·O면 끝 글자까지 모아 처리, ESC면 새 열을 다시 시작, 그 밖(Alt+글자)은 버린다.
    input(data){
      if(this.engine.connection!=='connected'||this.shell.editor)return;
      if(this.busy&&this.busy()){if(data.includes('\x03')){this.typeahead='';if(this.onInterrupt)this.onInterrupt();return;}this.typeahead=((this.typeahead||'')+data).slice(-TerminalView.LINE_LIMIT);return;} /* 0.14.0: 실행 중에 친 글자는 실제 터미널처럼 모아 두었다가 끝나면 이어 받는다(Ctrl+C는 모은 글자를 버림) */
      if(this.shell.pager){for(const ch of data){const k=ch===' '||ch==='\r'||ch==='\n'||ch==='f'||ch==='F'?'f':ch==='b'||ch==='B'?'b':ch==='q'||ch==='Q'?'q':null;if(k)this.command(k);}return;} // 운12(0.6.1)
      if(data.length>1&&/[\r\n]/.test(data))return this.pasteLines(data);
      for(const ch of data){
        if(ch!=='\t')this.tabKey=null;
        if(this.escape){this.escape+=ch;if(this.escape.length===2){if(ch!=='['&&ch!=='O')this.escape=ch==='\x1b'?ch:'';}else if(/[@-~]/.test(ch)){this.sequence(this.escape);this.escape='';}else if(this.escape.length>32)this.escape='';continue;}
        if(ch==='\x1b'){this.escape=ch;continue;}
        if(ch==='\r'||ch==='\n'){const value=this.buffer.join('');if(value.trim())this.command(value);else this.result('','',false);continue;}
        if(ch==='\x03'){if(this.onInterrupt&&this.onInterrupt())continue; /* T026: 진짜 실행 멈추기 */if(!this.term.hasSelection()){this.result(this.buffer.join('')+'^C','',false);}continue;}
        if(ch==='\x7f'||ch==='\b'){if(this.cursor)this.buffer.splice(--this.cursor,1);continue;}
        if(ch==='\x01'){this.cursor=0;continue;}if(ch==='\x05'){this.cursor=this.buffer.length;continue;}
        if(ch==='\x15'){this.buffer.splice(0,this.cursor);this.cursor=0;continue;}if(ch==='\x0b'){this.buffer.splice(this.cursor);continue;}
        if(ch==='\x0c'){this.term.write('\x1b[2J\x1b[H\x1b[3J');this.row=0;continue;}
        if(ch==='\t'){this.complete();continue;}if(ch>=' ')this.insert(ch);
      }
      this.redraw();
    }
    flushTail(){if(this.disposed)return;if(this.pendingTail){const t=this.pendingTail;this.pendingTail=null;this.insert(t);this.redraw();}if(this.typeahead&&!(this.busy&&this.busy())){const t=this.typeahead;this.typeahead='';for(const ch of t)this.input(ch);}} /* 한 글자씩: Enter 뒤 다시 실행 중이면 남은 글자는 또 모인다(붙여넣기 확인 창을 띄우지 않음) */
    dispose(){this.disposed=true;this.resize.disconnect();this.dataSubscription.dispose();this.term.textarea.removeEventListener('compositionend',this.onComposition);this.term.textarea.removeEventListener('compositionstart',this.onCompositionStart);this.term.textarea.removeEventListener('input',this.onInput,true);this.host.removeEventListener('paste',this.onPaste,true);this.host.removeEventListener('pointerup',this.onSelect);this.host.removeEventListener('click',this.onClick);this.term.dispose();}
  }
  TerminalView.PASTE_LIMIT=20;TerminalView.LINE_LIMIT=2048;
  global.HPCTraining.TerminalView=TerminalView;
})(window);
