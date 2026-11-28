(function (global) {
  'use strict';
  // 스크립트·명령 해설 창. 페이지 11(사용 교육)과 페이지 12(사용 모의)가 같이 쓴다.
  // R5: host(창 요소)와 상태(openScript·selectedLine·lastCommandTokens)는 이 객체가 가진다. 모의 화면이 다시 그려져도 같은 host를 다시 붙이므로 상태·포커스가 유지된다.
  // 접근성: 새 aria-live를 만들지 않는다. 줄을 고르면(Enter·Space) 포커스가 설명 제목(tabindex=-1)으로 간다. Esc 한 번 = 고른 줄로, 두 번 = 창 닫고 연 버튼으로.
  const H = global.HPCTraining = global.HPCTraining || {};
  let uid = 0;
  const el = (tag, text, attrs = {}) => { const x = document.createElement(tag); if (text !== null && text !== undefined) x.textContent = text; for (const [k, v] of Object.entries(attrs)) x.setAttribute(k, String(v)); return x; };
  // 0.7.1: shell=true(셸 문법 스위치 켬)이면 ||·2>&1·2>·;·<·&를 따로 떼어 낸다. 끔이면 0.7.0과 같은 나누기.
  const tokenize = (line, shell) => (String(line).match(shell ? /"[^"]*"|'[^']*'|2>&1|2>|>>|>|\|\||\||&&|;|<|&|[^\s>|;<&]+/g : /"[^"]*"|'[^']*'|>>|>|\||&&|[^\s>|]+/g) || []);

  // 해설 자료 + 파일 내용 → 창 모델 {id, title, lines:[{n, code, entry}]}. 줄 번호가 맞고 내용이 같은 항목(편집 칸 줄은 값이 달라도 인정), 또는 match 정규식.
  function buildModel(script, text, resolve = s => s) {
    const lines = String(text).replace(/\r\n?/g, '\n').replace(/\n$/, '').split('\n');
    const slot = s => s.replace(/^([A-Z][A-Z_]*(?: = | <- )|#define [A-Z][A-Z_]* ).*$/, '$1');
    return { id: script.id, title: script.title, lines: lines.map((code, i) => {
      const n = i + 1;
      let entry = script.lines.find(x => x.line === n && (x.code === code || slot(x.code) === slot(code) && slot(code) !== code));
      if (!entry) entry = script.lines.find(x => x.match && new RegExp(x.match).test(code)) || null;
      return { n, code, entry: entry && { role: resolve(entry.role), syntax: resolve(entry.syntax), why: entry.why_hpc ? resolve(entry.why_hpc) : '' } };
    }) };
  }

  class ExplainPane {
    // options: commands(해설 자료 commands.json), resolve(자리표 풀기), onLineViewed(scriptId, n), label(창 이름 접미어), shell(셸 문법 켬, 0.7.1)
    constructor(options = {}) {
      this.options = options; this.id = 'hpc-explain-' + (++uid);
      this.openScript = null; this.selectedLine = null; this.lastCommandTokens = null; this.selectedToken = null; this.trigger = null;
      this.host = el('section', null, { class: 'hpc-explain', 'aria-labelledby': this.id + '-title', 'data-hpc-explain-host': 'true' });
      this.host.hidden = true;
      this.host.addEventListener('keydown', e => this.key(e));
    }
    open(model, trigger) {
      this.openScript = model; this.trigger = trigger || document.activeElement; this.selectedLine = null;
      this.render();
      this.host.scrollIntoView?.({ block: 'nearest' });
      this.lineButtons()[0]?.focus();
    }
    close() {
      this.openScript = null; this.selectedLine = null; this.render();
      const back = this.trigger && (this.trigger.isConnected ? this.trigger : H.findAgain?.(this.trigger));
      back?.focus?.();
    }
    // 명령을 실행한 뒤 그 명령의 낱말 칩 줄. 명령을 실행하기 전에는 아무것도 보이지 않는다.
    showCommand(line, extra) {
      this.lastCommandTokens = tokenize(line, !!this.options.shell).slice(0, 24); this.selectedToken = null; this.commandExtra = extra || null;
      if (!this.openScript) this.render();
    }
    clearCommand() { this.lastCommandTokens = null; this.selectedToken = null; this.commandExtra = null; this.render(); }
    lineButtons() { return [...this.host.querySelectorAll('[data-hpc-line]')]; }
    select(n) {
      this.selectedLine = n; this.render();
      this.options.onLineViewed?.(this.openScript.id, n);
      this.host.querySelector('#' + this.id + '-role')?.focus();
    }
    // 낱말(토큰) → 설명. 명령 이름·옵션·연산자·경로·값.
    explainToken(tokens, i) {
      const cmds = this.options.commands?.commands || {}, ops = this.options.commands?.operators || {}, resolve = this.options.resolve || (s => s);
      const keyOf = name => Object.keys(cmds).find(k => resolve(k) === name);
      const t = tokens[i];
      if (ops[t]) return { kind: '연결', note: ops[t] };
      const shell = !!this.options.shell, seps = shell ? ['|', '&&', '||', ';', '&'] : ['|', '&&'];
      const start = tokens.slice(0, i + 1).map((x, j) => (j === 0 || seps.includes(tokens[j - 1])) ? j : -1).filter(j => j >= 0).pop();
      const verb = keyOf(tokens[start]);
      if (i === start) return verb ? { kind: '명령', note: resolve(cmds[verb].role) } : { kind: '명령', note: '이 연습에서 해설이 없는 명령입니다.' };
      const spec = verb ? cmds[verb] : null;
      if (tokens[i - 1] === '>' || tokens[i - 1] === '>>') return { kind: '파일', note: '출력을 받을 파일' };
      if (shell && tokens[i - 1] === '2>') return { kind: '파일', note: '오류 메시지를 받을 파일' };
      if (shell && tokens[i - 1] === '<') return { kind: '파일', note: '입력으로 넣을 파일' };
      if (spec?.flags?.[t]) return { kind: '옵션', note: resolve(spec.flags[t]) };
      if (/^-/.test(t)) return { kind: '옵션', note: '옵션' };
      if (/[/.]/.test(t)) return { kind: '경로', note: spec?.args ? resolve(spec.args) : '파일·폴더 이름(현재 폴더 기준)' };
      return { kind: '값', note: spec?.args ? resolve(spec.args) : '명령에 넘기는 값' };
    }
    render() {
      const focused = document.activeElement, inside = this.host.contains(focused);
      const focusKey = inside ? (focused.dataset?.hpcLine ? 'line:' + focused.dataset.hpcLine : focused.dataset?.hpcToken ? 'token:' + focused.dataset.hpcToken : focused.id) : null;
      this.host.replaceChildren();
      const model = this.openScript, tokens = this.lastCommandTokens;
      this.host.hidden = !model && !tokens;
      this.host.classList.toggle('is-open', !!model);
      if (model) {
        const head = el('div', null, { class: 'hpc-explain-head' });
        head.append(el('h3', model.title + ' 해설', { id: this.id + '-title' }));
        const close = el('button', '닫기', { type: 'button', 'aria-label': model.title + ' 해설 닫기', 'data-hpc-explain-close': 'true', id: this.id + '-close' });
        close.addEventListener('click', () => this.close());
        head.append(close); this.host.append(head);
        const body = el('div', null, { class: 'hpc-explain-body' }), list = el('ol', null, { class: 'hpc-explain-lines', 'aria-label': model.title });
        const explainable = model.lines.filter(l => l.entry), current = this.selectedLine ?? explainable[0]?.n;
        for (const line of model.lines) {
          const li = el('li');
          if (line.entry) {
            // 이름은 내용에서(보이는 글자 = 접근 이름, WCAG 2.5.3): '3' + 화면 낭독용 '행: ' + 코드 → '3행: data = …'
            const b = el('button', null, { type: 'button', 'data-hpc-line': line.n, tabindex: line.n === current ? '0' : '-1' });
            if (line.n === this.selectedLine) b.setAttribute('aria-current', 'true');
            b.append(el('span', String(line.n), { class: 'hpc-explain-num' }), el('span', '행: ', { class: 'hpc-training-sr' }), el('code', line.code));
            b.addEventListener('click', () => this.select(line.n));
            li.append(b);
          } else {
            li.className = 'is-plain';
            li.append(el('span', String(line.n), { class: 'hpc-explain-num', 'aria-hidden': 'true' }), el('code', line.code));
          }
          list.append(li);
        }
        const detail = el('div', null, { class: 'hpc-explain-detail' });
        const chosen = model.lines.find(l => l.n === this.selectedLine)?.entry;
        if (chosen) {
          detail.append(el('h4', this.selectedLine + '행 · ' + chosen.role, { id: this.id + '-role', tabindex: '-1' }));
          detail.append(el('p', null, { class: 'hpc-explain-syntax' }));
          detail.lastChild.append(el('code', chosen.syntax));
          if (chosen.why) { const p = el('p', null, { class: 'hpc-explain-why' }); p.append(el('strong', 'HPC'), ' ' + chosen.why); detail.append(p); }
        }
        body.append(list, detail); this.host.append(body);
      } else if (tokens) {
        const head = el('h3', '마지막 명령', { id: this.id + '-title', class: 'hpc-explain-chips-title' });
        const row = el('div', null, { class: 'hpc-explain-chips', role: 'group', 'aria-labelledby': this.id + '-title' });
        tokens.forEach((t, i) => {
          const b = el('button', t, { type: 'button', 'data-hpc-token': i, 'aria-pressed': String(this.selectedToken === i) });
          b.addEventListener('click', () => { this.selectedToken = this.selectedToken === i ? null : i; this.render(); if (this.selectedToken !== null) this.host.querySelector('#' + this.id + '-note')?.focus(); });
          row.append(b);
        });
        this.host.append(head, row);
        if (this.commandExtra) { const x = this.commandExtra, b = el('button', x.label, { type: 'button', 'data-hpc-explain-open': x.id }); b.addEventListener('click', () => x.open(b)); this.host.append(b); }
        if (this.selectedToken !== null) {
          const info = this.explainToken(tokens, this.selectedToken);
          const p = el('p', null, { id: this.id + '-note', tabindex: '-1', class: 'hpc-explain-note' });
          p.append(el('strong', tokens[this.selectedToken] + ' · ' + info.kind), ' ' + info.note);
          this.host.append(p);
        }
      }
      if (focusKey) {
        const again = focusKey.startsWith('line:') ? this.host.querySelector('[data-hpc-line="' + focusKey.slice(5) + '"]') : focusKey.startsWith('token:') ? this.host.querySelector('[data-hpc-token="' + focusKey.slice(6) + '"]') : focusKey && this.host.querySelector('#' + CSS.escape(focusKey));
        if (again && this.host.isConnected) again.focus({ preventScroll: true });
      }
    }
    key(e) {
      const t = e.target;
      if (t.dataset?.hpcLine) {
        const list = this.lineButtons(), i = list.indexOf(t);
        const next = { ArrowDown: i + 1, ArrowUp: i - 1, Home: 0, End: list.length - 1 }[e.key];
        if (next !== undefined) { e.preventDefault(); const b = list[Math.max(0, Math.min(list.length - 1, next))]; list.forEach(x => x.tabIndex = -1); b.tabIndex = 0; b.focus(); return; }
        if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); this.close(); return; }
      }
      if (e.key === 'Escape' && t.id === this.id + '-role') { e.preventDefault(); e.stopPropagation(); this.host.querySelector('[data-hpc-line="' + this.selectedLine + '"]')?.focus(); return; }
      if (e.key === 'Escape' && t.id === this.id + '-note') { e.preventDefault(); e.stopPropagation(); this.host.querySelector('[data-hpc-token="' + this.selectedToken + '"]')?.focus(); return; }
      if (e.key === 'Escape' && this.openScript && this.host.contains(t)) { e.preventDefault(); e.stopPropagation(); this.close(); }
    }
  }
  ExplainPane.buildModel = buildModel; ExplainPane.tokenize = tokenize;
  H.ExplainPane = ExplainPane;
})(typeof window !== 'undefined' ? window : globalThis);
