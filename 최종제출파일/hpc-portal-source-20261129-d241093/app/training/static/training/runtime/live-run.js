(function (global) {
  'use strict';
  // 0.15.0(D042)·0.16.0(D043): 코스 A 4장·코스 B·자유 실습의 python3·Rscript(module load superfarm 뒤)가 부르는 진짜 실행기. 엔진(cli-engine.js)이 req.env·cwd·파일을 넘기고
  // 표준 출력(output)·오류(stderr)·바뀐 파일·가상으로 쉰 시간(slept)을 받는다. 시간 제한: 언어마다 첫 실행 180초, 그다음 60초(받는 시간 제외).
  // T026(D018): 자유 실습 진짜 실행 조정기. 화면(simulator.js)이 「준비되지 않은 스크립트」 후보를 넘기면
  // Python은 작업자(py-worker.js)의 Pyodide, R은 webR로 학습자 브라우저 안에서 실제로 돌리고 결과를 돌려준다. 서버로 보내는 것은 없다.
  // 런타임은 관리자가 지정한 같은 사이트의 런타임 묶음 경로(config.live.base)에서 처음 실행할 때만 받는다.
  const H = global.HPCTraining = global.HPCTraining || {};
  // 화면 출력 칸은 한 번에 16,000자까지(H.clean). 안내 줄이 잘리지 않게 15,000자에서 줄 단위로 자른다.
  const TIMEOUT_MS = 30000, OUT_LIMIT = 15000, LOAD_MS = 300000;
  const cap = (s, long) => (long || s.length > OUT_LIMIT) ? s.slice(0, OUT_LIMIT).replace(/\n[^\n]*$/, '') + '\n(연습 안내) 출력이 길어 뒷부분을 생략했습니다.' : s;
  const mb = n => Math.max(1, Math.round((Number(n) || 0) / 1e6));

  // 휴대폰(거친 포인터만)·작업자/웹어셈블리가 없는 브라우저는 진짜 실행을 쓰지 않는다(결정 F).
  function supported() {
    try {
      if (typeof global.Worker === 'undefined' || typeof global.WebAssembly !== 'object') return false;
      const mm = q => !!(global.matchMedia && global.matchMedia(q).matches);
      return !(mm('(pointer: coarse)') && !mm('(pointer: fine)'));
    } catch (_) { return false; }
  }

  const R_TOOLS = `local({
  e <- new.env()
  e$.hpc_run <- function(path) {
    exprs <- tryCatch(parse(path, keep.source = FALSE, encoding = "UTF-8"), error = function(err) err)
    if (inherits(exprs, "error")) { cat("Error: ", conditionMessage(exprs), "\\nExecution halted\\n", sep = "", file = stderr()); return(1L) }
    for (i in seq_along(exprs)) {
      r <- tryCatch(withVisible(eval(exprs[[i]], globalenv())), error = function(err) err)
      if (inherits(r, "error")) {
        cl <- conditionCall(r)
        if (!is.null(cl) && identical(paste(deparse(cl, nlines = 1L), collapse = ""), "eval(exprs[[i]], globalenv())")) cl <- NULL
        cat(if (is.null(cl)) "Error: " else paste0("Error in ", paste(deparse(cl, nlines = 1L), collapse = ""), " : "), conditionMessage(r), "\\nExecution halted\\n", sep = "", file = stderr())
        return(1L)
      }
      if (r$visible) print(r$value)
    }
    0L
  }
  e$.hpc_reset <- function(cwd, env = character(0)) {
    rm(list = ls(globalenv(), all.names = TRUE), envir = globalenv())
    for (p in setdiff(search(), get(".hpc_base", envir = as.environment("hpc:tools")))) try(detach(p, character.only = TRUE), silent = TRUE)
    try(grDevices::graphics.off(), silent = TRUE)
    # 새 프로세스처럼: options()·환경 변수를 준비 직후 값으로
    tools <- as.environment("hpc:tools")
    try(options(get(".hpc_opts", envir = tools)), silent = TRUE)
    env0 <- get(".hpc_env", envir = tools); extra <- setdiff(names(Sys.getenv()), names(env0))
    if (length(extra)) Sys.unsetenv(extra)
    if (length(env0)) do.call(Sys.setenv, as.list(env0))
    if (length(env)) do.call(Sys.setenv, as.list(env))
    setwd(cwd)
    invisible(NULL)
  }
  e$.hpc_clear <- function(roots) { setwd("/"); for (r in roots) unlink(r, recursive = TRUE, force = TRUE); invisible(NULL) }
  e$.hpc_files <- function(roots) unlist(lapply(roots, function(r) list.files(r, recursive = TRUE, full.names = TRUE, all.files = TRUE)))
  attach(e, name = "hpc:tools")
})
try(utils::assignInNamespace("download.file", function(...) stop("cannot open URL: 계산 노드는 인터넷에 연결되지 않습니다(연습)"), "utils"), silent = TRUE)
options(repos = c(CRAN = ""))
assign(".hpc_base", search(), envir = as.environment("hpc:tools"))
assign(".hpc_opts", options(), envir = as.environment("hpc:tools"))
assign(".hpc_env", Sys.getenv(), envir = as.environment("hpc:tools"))`;

  class LiveRun {
    constructor(cfg) { this.cfg = cfg; this.ran = { python: 0, r: 0 }; this.py = null; this.pyReady = null; this.r = null; this.rReady = null; this.ts = null; this.seq = 0; this.used = { python: false, r: false }; this.current = null; }
    static supported() { return supported(); }
    // 그 언어를 이번 탭에서 처음 쓰면 한 줄 안내(받을 크기·판번호 차이). 0.5.1: 설명서에 처음 받는 양(first_bytes)이 있으면 그 값, 없으면 묶음 전체(최대).
    firstNotice(lang) {
      if (this.used[lang]) return '';
      const c = this.cfg[lang] || {}, name = lang === 'python' ? 'Python' : 'R';
      return '(연습 안내) 준비된 예제가 아니어서 브라우저 안 연습용 ' + name + ' ' + (c.version || '') + '(으)로 실제 실행합니다. 처음 한 번 ' + (c.first_bytes ? '약 ' + mb(c.first_bytes) : '최대 약 ' + mb(c.bytes)) + 'MB를 받습니다. 판번호는 --version 예시 값과 다를 수 있습니다. 멈추려면 Ctrl+C. 오픈소스 런타임의 라이선스는 자유 실습 도구의 「런타임 라이선스」에서 볼 수 있습니다.';
    }
    // 준비(내려받기)는 언어마다 하나. 멈추거나 실패하면 그 준비만 버린다(세대 번호로, 새로 시작한 준비를 건드리지 않음).
    ensurePython() {
      if (this.pyReady) return this.pyReady;
      const w = new global.Worker(this.cfg.worker + 'py-worker.js', { type: 'module' });
      this.py = w;
      const ready = new Promise((ok, no) => {
        w.onmessage = e => { if (e.data && e.data.type === 'ready') ok(e.data); else if (e.data && e.data.type === 'error') no(Error(e.data.message)); };
        w.onerror = e => { no(Error(e.message || 'Python 실행 준비 실패')); };
      });
      this.pyReady = ready;
      w.postMessage({ type: 'init', base: this.cfg.base, packages: (this.cfg.image && this.cfg.image.python && this.cfg.image.python.packages) || [] });
      ready.catch(() => { if (this.pyReady === ready) this.dropPython(); });
      return ready;
    }
    dropPython() { try { this.py && this.py.terminate(); } catch (_) {} this.py = null; this.pyReady = null; this.ran.python = 0; } // 새 작업자는 다시 첫 실행(180초)
    ensureR() {
      if (this.rReady) return this.rReady;
      const gen = this.rGen = (this.rGen || 0) + 1;
      const alive = w => { if (this.rGen !== gen) { try { w && w.close(); } catch (_) {} throw Error('R 준비를 멈췄습니다.'); } };
      const ready = (async () => {
        const mod = await import(this.cfg.base + 'webr/webr.js');
        alive(null);
        const w = new mod.WebR({ baseUrl: this.cfg.base + 'webr/', repoUrl: this.cfg.base + 'webr-repo/', interactive: false });
        this.r = w;
        await w.init(); alive(w);
        await w.installPackages((this.cfg.image && this.cfg.image.r && this.cfg.image.r.packages) || [], { quiet: true, repos: [this.cfg.base + 'webr-repo/'] }); alive(w);
        await w.evalRVoid(R_TOOLS); alive(w);
        const sp = await w.evalRString('paste(search(), collapse = ",")');
        if (!/hpc:tools/.test(sp)) throw Error('R 도구 준비 실패: ' + sp);
        return w;
      })();
      this.rReady = ready;
      ready.catch(() => { if (this.rReady === ready) this.dropR(); });
      return ready;
    }
    dropR() { this.rGen = (this.rGen || 0) + 1; try { this.r && this.r.close(); } catch (_) {} this.r = null; this.rReady = null; this.ran.r = 0; }
    // 준비에 시간 제한(느린 회선에서 멈춘 채 두지 않음). 넘으면 실패로 보고 준비된 예제 안내로 대신한다.
    loadWithin(p) { let t; return Promise.race([p, new Promise((_, no) => { t = setTimeout(() => no(Error('런타임을 ' + LOAD_MS / 1000 + '초 안에 받지 못했습니다.')), LOAD_MS); })]).finally(() => clearTimeout(t)); }

    // req: {lang, path, args, cwd, binds}, files: {절대 경로: 글자}, roots: [홈·현재 폴더·연결 폴더]
    // 돌려주는 값: {promise, cancel}. promise는 {output, exit, files, state: 'done'|'timeout'|'cancelled'|'failed'}.
    run(req, files, roots, dirs = []) {
      const id = ++this.seq; let settle, timer = null, finished = false;
      const promise = new Promise(ok => { settle = v => { if (finished) return; finished = true; clearTimeout(timer); this.current = null; ok(v); }; });
      const kill = () => { if (req.lang === 'python') this.dropPython(); else this.dropR(); };
      const cancel = reason => { if (finished) return; kill(); settle({ output: reason === 'user' ? '^C' : '', exit: 130, files: [], state: 'cancelled' }); };
      this.current = { id, cancel };
      const tmo = this.cfg.timeoutMs || (this.ran[req.lang] ? 60000 : 180000); const startTimer = () => { timer = setTimeout(() => { kill(); settle({ output: '(연습 안내) ' + tmo / 1000 + '초 안에 끝나지 않아 멈췄습니다. 반복문이 끝나는지 확인하세요.', exit: 124, files: [], state: 'timeout' }); }, tmo); };
      const fail = err => { kill(); settle({ output: '', exit: 1, files: [], state: 'failed', error: String(err && err.message || err) }); };
      (req.lang === 'python' ? this.runPython(req, files, roots, dirs, id, startTimer) : this.runR(req, files, roots, dirs, startTimer))
        .then(res => { this.used[req.lang] = true; this.ran[req.lang]++; settle(Object.assign({ state: 'done' }, res)); }, fail);
      return { promise, cancel };
    }
    async runPython(req, files, roots, dirs, id, startTimer) {
      await this.loadWithin(this.ensurePython());
      const w = this.py; startTimer();
      const res = await new Promise((ok, no) => {
        w.onmessage = e => { const d = e.data || {}; if (d.id !== id) return; if (d.type === 'done') ok(d); else if (d.type === 'error') no(Error(d.message)); };
        w.onerror = e => no(Error(e.message || 'Python 작업자 오류'));
        w.postMessage({ type: 'run', id, path: req.path, argv: req.args || [], cwd: req.cwd, roots, dirs, files, env: req.env || {} });
      });
      return { output: cap(res.output || '', res.truncated), stderr: cap(res.stderr || ''), slept: Number(res.slept) || 0, exit: Number(res.exit) || 0, files: (res.files || []).map(blobbed) };
    }
    async runR(req, files, roots, dirs, startTimer) {
      const w = await this.loadWithin(this.ensureR());
      const tools = 'as.environment("hpc:tools")';
      await w.evalRVoid(tools + '$.hpc_clear(' + rvec(roots) + ')');
      for (const [p, text] of Object.entries(files)) { await mkdirpAsync(w.FS, p.slice(0, p.lastIndexOf('/'))); await w.FS.writeFile(p, new TextEncoder().encode(text)); }
      for (const r of [...roots, ...dirs, req.cwd]) await mkdirpAsync(w.FS, r);
      const ev = Object.entries(req.env || {}).filter(([k]) => /^[A-Za-z_][A-Za-z0-9_]*$/.test(k));
      await w.evalRVoid(tools + '$.hpc_reset(' + JSON.stringify(req.cwd) + ', ' + (ev.length ? 'c(' + ev.map(([k, v]) => '`' + k + '` = ' + JSON.stringify(String(v))).join(', ') + ')' : 'character(0)') + ')');
      // 0.16.0: Rscript 파일.R 인자… → commandArgs(trailingOnly = TRUE)(교재 4.3). hpc:tools 에 두어 base 함수를 가린다(전역 환경은 비워 둠).
      const ra = 'c(' + (req.args || []).map(x => JSON.stringify(String(x))).join(', ') + ')';
      await w.evalRVoid('assign("commandArgs", function(trailingOnly = FALSE) { a <- ' + ra + '; if (trailingOnly) a else c("/opt/envs/superfarm/bin/R", "--no-echo", "--no-restore", ' + JSON.stringify('--file=' + req.path) + ', "--args", a) }, envir = ' + tools + ')');
      startTimer();
      const sh = await new w.Shelter();
      let output = '', stderr = '', exit = 1;
      try {
        const r = await sh.captureR(tools + '$.hpc_run(' + JSON.stringify(req.path) + ')', { withAutoprint: false, captureStreams: true, captureConditions: false, captureGraphics: false });
        output = r.output.filter(x => x.type !== 'stderr').map(x => String(x.data) + '\n').join('');
        stderr = r.output.filter(x => x.type === 'stderr').map(x => String(x.data) + '\n').join('');
        const rv = await r.result.toJs(); exit = Number(rv && rv.values ? rv.values[0] : 1);
      } finally { await sh.purge(); }
      const after = (await w.evalRRaw(tools + '$.hpc_files(' + rvec(roots) + ')', 'string[]')) || [];
      const out = [];
      for (const p of after) {
        if (out.length >= 20) break;
        let data; try { data = await w.FS.readFile(p); } catch (_) { continue; }
        if (!data || data.length > 2097152) continue;
        let text = null; try { text = new TextDecoder('utf-8', { fatal: true }).decode(data); if (/\u0000/.test(text)) text = null; } catch (_) { text = null; }
        if (text !== null && files[p] === text) continue;
        out.push(text !== null ? { path: p, text } : { path: p, kind: /\.png$/i.test(p) && data[0] === 0x89 && data[1] === 0x50 ? 'png' : 'data', data, bytes: data.length });
      }
      return { output: cap(output), stderr: cap(stderr), slept: 0, exit, files: out.map(blobbed) };
    }
    // C: 문법 검사 안내 한 줄(실행은 하지 않음). 오류가 없으면 빈 글자.
    async syntaxHint(lang, text) {
      if (lang !== 'c') return '';
      if (!this.ts) this.ts = (async () => {
        const m = await import(this.cfg.base + 'tree-sitter/web-tree-sitter.js');
        await m.Parser.init({ locateFile: () => this.cfg.base + 'tree-sitter/web-tree-sitter.wasm' });
        const lang = await m.Language.load(this.cfg.base + 'tree-sitter/tree-sitter-c.wasm');
        const p = new m.Parser(); p.setLanguage(lang); return p;
      })();
      const parser = await this.ts, tree = parser.parse(String(text || ''));
      try {
        let found = null;
        const visit = n => { if (found) return; if (n.isMissing || n.type === 'ERROR') { found = n; return; } for (const c of n.children) visit(c); };
        if (tree.rootNode.hasError) visit(tree.rootNode);
        if (!found) return '';
        const row = found.startPosition.row + 1, col = found.startPosition.column + 1;
        return found.isMissing ? '(연습 안내) 문법 검사: ' + row + '번째 줄 ' + col + '칸 근처에 「' + found.type + '」가 빠진 것 같습니다.' : '(연습 안내) 문법 검사: ' + row + '번째 줄 근처에 문법 오류가 있는 것 같습니다.';
      } finally { tree.delete(); }
    }
    cancelCurrent(reason) { if (this.current) this.current.cancel(reason); }
  }
  // 그림 등 이진 결과는 이 탭 안 주소(blob:)로만 보여 준다(서버로 보내지 않음).
  function blobbed(f) {
    if (typeof f.text === 'string') return { path: f.path, text: f.text };
    const url = f.kind === 'png' ? URL.createObjectURL(new Blob([f.data], { type: 'image/png' })) : null;
    return { path: f.path, kind: f.kind, url, bytes: f.bytes };
  }
  const rvec = list => 'c(' + list.map(x => JSON.stringify(String(x))).join(',') + ')';
  async function mkdirpAsync(fs, dir) { let cur = ''; for (const part of dir.split('/').filter(Boolean)) { cur += '/' + part; try { await fs.mkdir(cur); } catch (_) {} } }
  H.LiveRun = LiveRun;
})(typeof window !== 'undefined' ? window : globalThis);
