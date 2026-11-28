(function(H){
'use strict';
// nano 모양 편집 창(터미널 자리 안, 터미널과 같은 높이). 위: GNU nano (연습) | 파일 이름 | 수정됨, 가운데: 글 상자, 아래: ^O 저장 ^X 닫기 + 단추.
// Ctrl+O = 저장(창은 열린 채), Ctrl+X = 닫기(저장 안 한 변경이 있으면 저장할지 묻기). 버튼「저장하고 닫기」「편집 취소」는 그대로 둔다.
// 0.14.0(D039): vi(vim)로 열면 같은 창이 vi 방식으로 동작한다. 교재 2.3-1 표의 키만: i(입력 모드)·Esc(명령 모드)·:wq·:q!·:w·:q·dd(줄 지우기)·u(되돌리기).
// 편집 중인 글은 이 객체(메모리)에만 있다. 다시 그려도 같은 요소를 붙인다.
const n=(tag,text,attrs={})=>{const x=document.createElement(tag);if(text!==null&&text!==undefined)x.textContent=text;for(const [k,v] of Object.entries(attrs))x.setAttribute(k,String(v));return x;};
const b=(text,fn,attrs={})=>{const x=n('button',text,{type:'button',...attrs});x.addEventListener('click',fn);return x;};
class NanoView {
 // T019 P1-3: 편집 창은 연 탭(shell)에 묶는다. 저장·닫기는 다른 탭을 고른 뒤에도 그 탭으로 간다.
 constructor(engine,done,shell=engine.activeShell){this.engine=engine;this.done=done;this.shell=shell;this.path=null;this.host=null;}
 within(fn){return this.engine.withShell(this.shell,fn);}
 element(){
  const e=this.engine,editor=this.shell.editor;if(this.host&&this.path===editor)return this.host;
  this.path=editor;this.saved=e.files[editor]||'';this.vi=this.shell.editorMode==='vi';
  return this.vi?this.viElement():this.nanoElement();
 }
 nanoElement(){
  const host=n('section',null,{class:'hpc-nano','aria-label':'파일 편집'}),top=n('div',null,{class:'hpc-nano-top'});
  const mod=n('span','수정됨',{class:'hpc-nano-mod'});
  top.append(n('span','GNU nano (연습)'),n('strong',this.path.split('/').pop()),mod);
  const text=n('textarea',null,{id:'hpc-sim-editor',maxlength:64000,rows:14,spellcheck:'false',autocapitalize:'off'});text.value=this.saved;const dirty=()=>{mod.hidden=text.value===this.saved;};dirty();text.addEventListener('input',dirty);
  const status=n('p','',{class:'hpc-nano-status'}),ask=n('div',null,{class:'hpc-nano-ask',role:'group','aria-label':'저장 확인'});ask.hidden=true;
  ask.append(n('span','변경 내용을 저장할까요? '),b('예 (Y)',()=>this.close(true),{'data-hpc-nano':'yes'}),b('아니요 (N)',()=>this.close(false),{'data-hpc-nano':'no'}),b('취소',()=>{ask.hidden=true;text.focus();},{'data-hpc-nano':'cancel'}));
  const find=n('div',null,{class:'hpc-nano-ask hpc-nano-find',role:'search'}),findBox=n('input',null,{type:'text',id:'hpc-sim-nano-find',maxlength:80,spellcheck:'false',autocapitalize:'off','aria-label':'찾을 글자'});find.hidden=true;find.append(n('label','찾기: ',{for:'hpc-sim-nano-find'}),findBox,n('span','Enter 다음 찾기 · Esc 닫기'));
  findBox.addEventListener('keydown',ev=>{if(ev.key==='Escape'){ev.preventDefault();find.hidden=true;text.focus();return;}if(ev.key!=='Enter')return;ev.preventDefault();const q=findBox.value;if(!q)return;const v=text.value;let at=v.indexOf(q,text.selectionEnd);const wrapped=at<0;if(wrapped)at=v.indexOf(q);
   if(at<0){status.textContent='[ "'+q+'" 을(를) 찾지 못했습니다 ]';return;}text.focus();text.setSelectionRange(at,at+q.length);const lh=parseFloat(getComputedStyle(text).lineHeight)||19;text.scrollTop=Math.max(0,(v.slice(0,at).split('\n').length-3)*lh);status.textContent='[ '+v.slice(0,at).split('\n').length+'번째 줄'+(wrapped?' (처음부터 다시 찾음)':'')+' — F6 뒤 Enter 로 다음 ]';find.hidden=true;});
  const keys=n('div',null,{class:'hpc-nano-keys','aria-hidden':'true'});[['^O','저장'],['^X','닫기'],['^K','줄 잘라내기'],['^U','붙이기'],['F6','찾기']].forEach(([k,t])=>{const item=n('span');item.append(n('kbd',k),' '+t);keys.append(item);});
  const actions=n('div',null,{class:'hpc-nano-actions'});actions.append(b('저장하고 닫기',()=>this.close(true)),b('편집 취소',()=>this.close(false)));
  const bottom=n('div',null,{class:'hpc-nano-bottom'});bottom.append(keys,actions);
  host.append(top,n('label','연습 파일 편집: '+this.path,{for:'hpc-sim-editor',class:'hpc-nano-label'}),text,status,find,ask,bottom);
  text.addEventListener('keydown',ev=>{
   if(!ask.hidden&&!ev.ctrlKey){const k=ev.key.toLowerCase();if(k==='y'||k==='n'){ev.preventDefault();this.close(k==='y');return;}if(ev.key==='Escape'){ev.preventDefault();ask.hidden=true;return;}}
   if(ev.key==='F6'||(ev.ctrlKey&&!ev.altKey&&!ev.metaKey&&ev.key.toLowerCase()==='w')){ev.preventDefault();ask.hidden=true;find.hidden=false;status.textContent='';findBox.focus();findBox.select();return;}
   if(!ev.ctrlKey||ev.altKey||ev.metaKey||!['o','x','k','u'].includes(ev.key.toLowerCase()))return;ev.preventDefault();
   // ^K: 커서가 있는 줄을 잘라 둔다(이어서 누르면 모아 둔다). ^U: 잘라 둔 줄을 커서 줄 앞에 붙인다. (QA 2026-11-26: ^K 가 동작하지 않았다)
   if(ev.key.toLowerCase()==='k'){const v=text.value,pos=text.selectionStart,start=v.lastIndexOf('\n',pos-1)+1;let end=v.indexOf('\n',pos);end=end<0?v.length:end+1;if(start===end){status.textContent='[ 잘라낼 줄이 없습니다 ]';return;}
    const line=v.slice(start,end);this.cut=(this.cutAt===start&&this.cutValue===v?this.cut:'')+(line.endsWith('\n')?line:line+'\n');text.value=v.slice(0,start)+v.slice(end);text.selectionStart=text.selectionEnd=Math.min(start,text.value.length);this.cutAt=start;this.cutValue=text.value;dirty();status.textContent='[ 한 줄 잘라냄 — ^U 로 붙입니다 ]';return;}
   if(ev.key.toLowerCase()==='u'){if(!this.cut){status.textContent='[ 잘라 둔 줄이 없습니다 ]';return;}const v=text.value,pos=text.selectionStart,start=v.lastIndexOf('\n',pos-1)+1;if((v.length+this.cut.length)>64000){status.textContent='[ 파일이 너무 커서 붙이지 못했습니다 ]';return;}
    text.value=v.slice(0,start)+this.cut+v.slice(start);text.selectionStart=text.selectionEnd=start+this.cut.length;this.cutAt=-1;dirty();status.textContent='[ 붙였습니다 ]';return;}
   if(ev.key.toLowerCase()==='o'){this.within(()=>this.engine.writeEditor(text.value));this.saved=text.value;dirty();status.textContent='[ '+text.value.split('\n').length+'줄 저장함 ]';return;}
   if(text.value===this.saved){this.close(false);return;}
   ask.hidden=false;status.textContent='';ask.querySelector('[data-hpc-nano="yes"]').focus();
  });
  ask.addEventListener('keydown',ev=>{const k=ev.key.toLowerCase();if(k==='y'||k==='n'){ev.preventDefault();this.close(k==='y');}else if(ev.key==='Escape'){ev.preventDefault();ask.hidden=true;text.focus();}});
  this.text=text;this.host=host;return host;
 }
 // vi: 명령 모드(글 상자 읽기 전용, 커서 이동만)와 입력 모드. 아래 줄에 모드와 : 명령 칸.
 viElement(){
  const host=n('section',null,{class:'hpc-nano hpc-vi','aria-label':'파일 편집 (vi)'}),top=n('div',null,{class:'hpc-nano-top'});
  const mod=n('span','수정됨',{class:'hpc-nano-mod'}),name=this.path.split('/').pop(),isNew=!(this.path in this.engine.files);
  top.append(n('span','vi (연습)'),n('strong',name),mod);
  const text=n('textarea',null,{id:'hpc-sim-editor',maxlength:64000,rows:14,spellcheck:'false',autocapitalize:'off','aria-describedby':'hpc-vi-mode'});text.value=this.saved;
  const dirty=()=>{mod.hidden=text.value===this.saved;};dirty();text.addEventListener('input',()=>{dirty();});
  const mode=n('p','',{class:'hpc-nano-status hpc-vi-mode',id:'hpc-vi-mode'}),cmdBox=n('form',null,{class:'hpc-vi-cmd'}),cmd=n('input',null,{id:'hpc-vi-cmd',autocomplete:'off',spellcheck:'false','aria-label':'vi 명령 (:wq 등)'});cmdBox.append(n('span',':',{'aria-hidden':'true'}),cmd);cmdBox.hidden=true;
  const keys=n('div',null,{class:'hpc-nano-keys','aria-hidden':'true'});[['i','입력 모드'],['Esc','명령 모드'],[':wq','저장 후 끝'],[':q!','저장 안 하고 끝'],['dd','줄 지우기'],['u','되돌리기']].forEach(([k,t])=>{const item=n('span');item.append(n('kbd',k),' '+t);keys.append(item);});
  const actions=n('div',null,{class:'hpc-nano-actions'});actions.append(b('저장하고 닫기 (:wq)',()=>this.close(true)),b('편집 취소 (:q!)',()=>this.close(false)));
  const bottom=n('div',null,{class:'hpc-nano-bottom'});bottom.append(keys,actions);
  host.append(top,n('label','연습 파일 편집(vi): '+this.path,{for:'hpc-sim-editor',class:'hpc-nano-label'}),text,mode,cmdBox,bottom);
  const undo=[];let insert=false,pendingD=false;
  const setMode=(ins,msg)=>{insert=ins;text.readOnly=!ins;mode.textContent=msg??(ins?'-- INSERT --':'"'+name+'"'+(isNew?' [New]':'')+' — 명령 모드 (i: 입력, :wq 저장 후 끝)');};
  const lineRange=()=>{const v=text.value,pos=text.selectionStart,start=v.lastIndexOf('\n',pos-1)+1;let end=v.indexOf('\n',pos);end=end<0?v.length:end+1;return [start,end];};
  setMode(false);
  text.addEventListener('keydown',ev=>{
   if(ev.ctrlKey||ev.altKey||ev.metaKey)return;
   if(insert){if(ev.key==='Escape'){ev.preventDefault();ev.stopPropagation();setMode(false);}return;}
   const k=ev.key;
   if(['ArrowLeft','ArrowRight','ArrowUp','ArrowDown','Home','End','PageUp','PageDown','Tab'].includes(k))return;
   ev.preventDefault();
   if(k==='i'||k==='a'){undo.push(text.value);if(k==='a')text.selectionStart=text.selectionEnd=Math.min(text.value.length,text.selectionStart+1);setMode(true);return;}
   if(k==='o'){undo.push(text.value);const [,end]=lineRange(),v=text.value,at=end&&v[end-1]==='\n'?end:v.length,add=at===v.length&&v&&!v.endsWith('\n')?'\n':'';text.value=v.slice(0,at)+add+'\n'+v.slice(at);text.selectionStart=text.selectionEnd=at+add.length;dirty();setMode(true);return;}
   if(k==='d'){if(pendingD){pendingD=false;undo.push(text.value);const [s,eIdx]=lineRange();text.value=text.value.slice(0,s)+text.value.slice(eIdx);text.selectionStart=text.selectionEnd=Math.min(s,text.value.length);dirty();mode.textContent='1줄을 지웠습니다 (u: 되돌리기)';}else pendingD=true;return;}
   pendingD=false;
   if(k==='u'){if(undo.length){text.value=undo.pop();dirty();mode.textContent='1 change; before #'+(undo.length+1);}else mode.textContent='Already at oldest change';return;}
   if(k===':'){cmdBox.hidden=false;cmd.value='';cmd.focus();return;}
   if(k==='Escape'){setMode(false);return;}
  });
  cmdBox.addEventListener('submit',ev=>{ev.preventDefault();const c=cmd.value.trim();cmdBox.hidden=true;
   const changed=text.value!==this.saved;
   if(c==='wq'||c==='x'||c==='wq!'){this.close(true);return;}
   if(c==='w'){this.within(()=>this.engine.writeEditor(text.value));this.saved=text.value;dirty();setMode(false,'"'+name+'" '+text.value.split('\n').length+'L written');text.focus();return;}
   if(c==='q!'){this.close(false);return;}
   if(c==='q'){if(changed){setMode(false,'E37: No write since last change (add ! to override)');text.focus();return;}this.close(false);return;}
   setMode(false,'E492: Not an editor command: '+c+'   (연습장 vi는 :w :q :wq :q! 만 씁니다)');text.focus();});
  cmd.addEventListener('keydown',ev=>{if(ev.key==='Escape'){ev.preventDefault();cmdBox.hidden=true;setMode(false);text.focus();}});
  this.text=text;this.host=host;return host;
 }
 close(save){this.within(()=>{if(save)this.engine.saveEditor(this.text.value);else this.engine.closeEditor();});this.host=null;this.path=null;this.done();}
}
H.NanoView=NanoView;
})(window.HPCTraining);
