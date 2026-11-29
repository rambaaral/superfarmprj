/* 사용 모의(hpc-training 0.14.0, D039) — 가상 클러스터: PBS 작업 관리(qsub·qstat·qdel·pbsnodes)와 ALPS 예약 모형.
   hpc-remote-sim 0.1.1의 cluster.js를 옮겨 와 사용 교육 3장의 교육용 가상값에 맞췄다.
   - 노드: 2소켓 × 32코어 = 64코어, 256GB. 큐: debug(2노드·30분), normal(64노드·24시간), long(16노드·72시간).
   - 작업 번호: 128450.pbs01 꼴. MOM: mom01. 작업 배열(#PBS -J 1-5)을 지원한다(128450[].pbs01, 하위 128450[1].pbs01).
   시간은 가상 시계(advance)로만 흐른다. 상태 조회(qstat)는 작업을 진행시키지 않는다. 진행은 시간만이 만든다. */
(function (root) {
  'use strict';
  var H = root.HPCTraining = root.HPCTraining || {};
  var QDELAY = 2000, MINRUN = 3;

  function pad2(n) { return (n < 10 ? '0' : '') + n; }
  function hms(sec) { sec = Math.max(0, Math.floor(sec)); return pad2(Math.floor(sec / 3600)) + ':' + pad2(Math.floor(sec % 3600 / 60)) + ':' + pad2(sec % 60); }
  function parseWall(s) {
    if (!/^\d+(:\d{1,2}){0,2}$/.test(s)) return NaN;
    return s.split(':').reduce(function (t, p) { return t * 60 + Number(p); }, 0);
  }
  function parseMem(s) { var m = /^(\d+)\s*(b|kb|mb|gb|tb)?$/i.exec(s); if (!m) return NaN; var u = (m[2] || 'b').toLowerCase(); return Number(m[1]) * ({ b: 1 / 1048576, kb: 1 / 1024, mb: 1, gb: 1024, tb: 1048576 })[u]; }
  function padEnd(s, n) { s = String(s); return s.length >= n ? s : s + new Array(n - s.length + 1).join(' '); }
  function padStart(s, n) { s = String(s); return s.length >= n ? s : new Array(n - s.length + 1).join(' ') + s; }
  function splitArgs(s) { var out = [], m, re = /"([^"]*)"|'([^']*)'|(\S+)/g; while ((m = re.exec(s))) out.push(m[1] !== undefined ? m[1] : m[2] !== undefined ? m[2] : m[3]); return out; }

  var VALUE_OPTS = 'NqloejAmMvrSWapkcCuPRJ', FLAG_OPTS = 'VIhfzXG';
  /** qsub 옵션을 읽는다. 반환 {opts, rest} 또는 {error}. */
  function parseQsubArgs(argv) {
    var o = { l: [] }, rest = [];
    for (var i = 0; i < argv.length; i++) {
      var a = argv[i];
      if (a === '--') { rest = rest.concat(argv.slice(i + 1)); break; }
      if (a === '--version') { o.version = true; continue; }
      if (a[0] !== '-' || a.length < 2) { rest.push(a); continue; }
      var c = a[1];
      if (FLAG_OPTS.indexOf(c) >= 0) { o[c] = true; if (a.length > 2) { argv.splice(i + 1, 0, '-' + a.slice(2)); } continue; }
      if (VALUE_OPTS.indexOf(c) < 0) return { error: "qsub: invalid option -- '" + c + "'" };
      var v = a.length > 2 ? a.slice(2) : argv[++i];
      if (v === undefined) return { error: "qsub: option requires an argument -- '" + c + "'" };
      if (c === 'l') o.l.push(v); else o[c] = v;
    }
    return { opts: o, rest: rest };
  }
  /** 스크립트 머리의 #PBS 지시문을 모은다(첫 실행 줄 앞까지만 읽는다 — 실제 PBS와 같다). 줄 끝 설명(# …)은 뺀다. */
  function directives(text) {
    var out = [], lines = String(text).split('\n');
    for (var i = 0; i < lines.length; i++) {
      var t = lines[i].replace(/\r$/, '').trim();
      if (i === 0 && /^#!/.test(t)) continue;
      if (t === '') continue;
      if (t[0] !== '#') break;
      var m = /^#PBS\s+(.*)$/.exec(t);
      if (m) out = out.concat(splitArgs(m[1].replace(/\s+#.*$/, '')));
    }
    return out;
  }
  /** 작업 배열 범위 1-5 · 1-10:2 → 번호 목록. 틀리면 null. */
  function arrayRange(s) {
    var m = /^(\d+)-(\d+)(?::(\d+))?$/.exec(String(s));
    if (!m) return null;
    var a = Number(m[1]), b = Number(m[2]), st = Number(m[3] || 1), out = [];
    if (b <= a || st < 1) return null;
    for (var i = a; i <= b; i += st) out.push(i);
    return out.length <= 32 ? out : null;
  }

  var DEFAULTS = {
    server: 'pbs01', mom: 'mom01', loginHost: 'login01', coresPerNode: 64, memPerNode: 256, nodeCount: 72, firstJobId: 128450, firstApid: 90412, firstResid: 5510,
    queues: { debug: { maxWall: 1800, maxNodes: 2 }, normal: { maxWall: 86400, maxNodes: 64, def: true }, long: { maxWall: 259200, maxNodes: 16 } },
    defaultWall: 3600
  };

  class Cluster {
    constructor(cfg) {
      cfg = Object.assign({}, DEFAULTS, cfg || {});
      this.server = cfg.server; this.mom = cfg.mom; this.loginHost = cfg.loginHost;
      this.coresPerNode = cfg.coresPerNode; this.memPerNode = cfg.memPerNode;
      this.nodes = []; for (var i = 0; i < cfg.nodeCount; i++) this.nodes.push({ name: 'nid' + String(142 + i).padStart(5, '0'), job: null });
      this.queues = cfg.queues; this.defaultWall = cfg.defaultWall;
      this.jobs = []; this.seq = cfg.firstJobId; this.offset = 0; this.apid = cfg.firstApid - 1; this.resid = cfg.firstResid - 1;
      this.runner = null; this.fs = null; this.lastFree = 0; this.onchange = null;
      this.busy = Promise.resolve();
      this.clock = cfg.clock || function () { return Date.now(); };
    }
    now() { return this.clock() + this.offset; }
    /** 가상 시간을 sec초 건너뛴다. */
    advance(sec) { this.offset += sec * 1000; return this.tick(); }
    jobId(j) { return (j.parent ? j.parent.seq + '[' + j.index + ']' : j.array ? j.seq + '[]' : String(j.seq)) + '.' + this.server; }
    find(idstr) {
      var m = /^(\d+)(?:\[(\d*)\])?(?:\.[\w-]+)?$/.exec(String(idstr).trim());
      if (!m) return null;
      var seq = Number(m[1]), idx = m[2];
      var top = this.jobs.filter(function (j) { return j.seq === seq && !j.parent; })[0] || null;
      if (!top) return null;
      if (idx !== undefined && idx !== '') return (top.subjobs || []).filter(function (s) { return s.index === Number(idx); })[0] || null;
      return top;
    }
    /** 실제로 노드를 받는 작업(배열 부모는 빼고 하위 작업을 넣는다). */
    runnable() { var out = []; this.jobs.forEach(function (j) { if (j.array) out = out.concat(j.subjobs); else out.push(j); }); return out; }

    /** req: {user, home, workdir, scriptName, scriptText, argv(qsub 명령줄 인자), env, host}. 반환 {job} 또는 {error}. */
    submit(req) {
      var cli = parseQsubArgs((req.argv || []).slice());
      if (cli.error) return cli;
      var o = cli.opts, text = req.scriptText || '', self = this;
      if (!o.I) {
        var dir = parseQsubArgs(directives(text));
        if (dir.error) return dir;
        var merged = dir.opts;
        Object.keys(o).forEach(function (k) { if (k === 'l') merged.l = merged.l.concat(o.l); else merged[k] = o[k]; });
        o = merged;
      }
      var indices = null;
      if (o.J) { if (o.I) return { error: 'qsub: -J and -I cannot be used together' }; indices = arrayRange(o.J); if (!indices) return { error: 'qsub: illegal -J value' }; }
      var res = { select: 1, ncpus: 1, mpiprocs: null, ompthreads: null, mem: null, walltime: null }, err = null;
      o.l.forEach(function (item) {
        item.split(',').forEach(function (kv) {
          if (err || !kv) return;
          var eqi = kv.indexOf('='), k = eqi < 0 ? kv : kv.slice(0, eqi), v = eqi < 0 ? '' : kv.slice(eqi + 1);
          var chunk = function (spec, countKey) {
            if (spec.indexOf('+') >= 0) { err = 'qsub: 모의 환경은 select의 여러 묶음(+)을 지원하지 않습니다'; return; }
            var parts = spec.split(':'), n = Number(parts[0]);
            if (!/^\d+$/.test(parts[0]) || n < 1) { err = 'qsub: Illegal attribute or resource value Resource_List.' + countKey; return; }
            res.select = n;
            parts.slice(1).forEach(function (p) {
              var q = p.split('='), pk = q[0], pv = q[1] || '';
              if (pk === 'ncpus' || pk === 'ppn') { if (!/^\d+$/.test(pv) || Number(pv) < 1) err = 'qsub: Illegal attribute or resource value Resource_List.' + pk; else res.ncpus = Number(pv); }
              else if (pk === 'mpiprocs') { if (!/^\d+$/.test(pv)) err = 'qsub: Illegal attribute or resource value Resource_List.mpiprocs'; else res.mpiprocs = Number(pv); }
              else if (pk === 'ompthreads') { if (!/^\d+$/.test(pv)) err = 'qsub: Illegal attribute or resource value Resource_List.ompthreads'; else res.ompthreads = Number(pv); }
              else if (pk === 'mem') { if (isNaN(parseMem(pv))) err = 'qsub: Illegal attribute or resource value Resource_List.mem'; else res.mem = pv; }
              else if (pk === 'ngpus' || pk === 'host' || pk === 'vnode' || pk === 'model') { /* 읽기만 하고 넘긴다 */ }
              else err = 'qsub: Unknown resource: ' + pk;
            });
          };
          switch (k) {
            case 'select': chunk(v, 'select'); break;
            case 'nodes': chunk(v, 'nodes'); break;
            case 'ncpus': if (!/^\d+$/.test(v) || Number(v) < 1) err = 'qsub: Illegal attribute or resource value Resource_List.ncpus'; else res.ncpus = Number(v); break;
            case 'mpiprocs': res.mpiprocs = Number(v) || null; break;
            case 'mem': if (isNaN(parseMem(v))) err = 'qsub: Illegal attribute or resource value Resource_List.mem'; else res.mem = v; break;
            case 'walltime': if (isNaN(parseWall(v)) || parseWall(v) < 1) err = 'qsub: Illegal attribute or resource value Resource_List.walltime'; else res.walltime = parseWall(v); break;
            case 'place': case 'cput': case 'pmem': case 'vmem': case 'software': case 'arch': case 'host': break;
            default: err = 'qsub: Unknown resource Resource_List.' + k;
          }
        });
      });
      if (err) return { error: err };
      var qname = o.q || Object.keys(this.queues).filter(function (q) { return self.queues[q].def; })[0];
      qname = String(qname).split('@')[0];
      var q = Object.prototype.hasOwnProperty.call(this.queues, qname) ? this.queues[qname] : null;
      if (!q) return { error: 'qsub: Unknown queue' };
      if (res.walltime === null) res.walltime = Math.min(this.defaultWall, q.maxWall);
      if (res.ncpus > this.coresPerNode || res.select > q.maxNodes || res.walltime > q.maxWall || (res.mem && parseMem(res.mem) > this.memPerNode * 1024)) return { error: 'qsub: Job violates queue and/or server resource limits' };
      var name = o.N || (o.I || !req.scriptName ? 'STDIN' : req.scriptName.split('/').pop());
      if (!/^[A-Za-z0-9+_.-][\x21-\x7e]{0,235}$/.test(name) || /\s/.test(name)) return { error: 'qsub: illegal -N value' };
      if (o.j && !/^(oe|eo|n)$/.test(o.j)) return { error: 'qsub: illegal -j value' };
      var seq = this.seq++, wd = req.workdir;
      var resolve = function (p, suffix) {
        if (!p) return wd + '/' + name + suffix;
        p = String(p).replace(/^[^:\/]*:/, '');
        if (p[0] !== '/') p = wd + '/' + p;
        if (/\/$/.test(p) || (req.isDir && req.isDir(p))) p = p.replace(/\/$/, '') + '/' + name + suffix;
        return p;
      };
      var base = {
        name: name, user: req.user, queue: qname, script: text, scriptName: req.scriptName || '', workdir: wd, home: req.home, host: req.host || this.loginHost,
        select: res.select, ncpus: res.ncpus, mpiprocs: res.mpiprocs === null ? res.ncpus : res.mpiprocs, ompthreads: res.ompthreads, mem: res.mem, walltime: res.walltime,
        state: 'Q', qtime: this.now(), stime: 0, ftime: 0, end: 0, nodes: [], interactive: !!o.I, join: o.j === 'oe' || o.j === 'eo' ? o.j : '',
        account: o.A || '', vars: o.v || '', exportAll: !!o.V, env: req.env || {}, exit: null, comment: '', res: null
      };
      var job = Object.assign({}, base, { seq: seq, session: 20000 + (seq % 9000), oPath: resolve(o.o, '.o' + seq), ePath: resolve(o.e, '.e' + seq) });
      if (indices) {
        job.array = o.J; job.state = 'Q';
        // 하위 작업의 출력 파일: 이름.o번호.인덱스(실제 PBS Pro와 같다). -o/-e를 준 경우에도 인덱스를 붙인다.
        job.subjobs = indices.map(function (ix) {
          return Object.assign({}, base, { parent: job, index: ix, seq: seq, session: 21000 + ix, oPath: (o.o ? resolve(o.o, '') : wd + '/' + name + '.o' + seq) + '.' + ix, ePath: (o.e ? resolve(o.e, '') : wd + '/' + name + '.e' + seq) + '.' + ix, env: Object.assign({}, req.env || {}) });
        });
      }
      this.jobs.push(job);
      return { job: job };
    }

    tick() {
      var self = this;
      // 작업 스크립트 안에서 부른 qstat·apstat 은 지금 도는 tick 안에서 실행된다. 다시 줄을 서면 서로를 기다리게 된다.
      if (this.inRunner) return Promise.resolve();
      this.busy = this.busy.then(function () { return self._tick(); }).catch(function (e) { if (typeof console !== 'undefined') console.error('[hpc-training] tick', e); });
      return this.busy;
    }
    async _tick() {
      var now = this.now(), changed = true, guard = 0, any = false;
      while (changed && guard++ < 500) {
        changed = false;
        var all = this.runnable();
        var running = all.filter(function (j) { return j.state === 'R'; }).sort(function (a, b) { return a.end - b.end; });
        for (var i = 0; i < running.length; i++) if (running[i].end <= now) { await this.finish(running[i], running[i].end, false); changed = true; }
        for (var k = 0; k < all.length; k++) {
          var j = all[k];
          if (j.state !== 'Q') continue;
          var free = this.nodes.filter(function (n) { return !n.job; }), ready = Math.max(j.qtime + QDELAY, this.lastFree);
          if (free.length >= j.select && ready <= now) { await this.start(j, ready, free); changed = true; continue; }
          j.comment = free.length < j.select ? 'Not Running: Insufficient amount of resource: ncpus' : '';
          break; // 엄격한 선입선출: 앞 작업이 못 뜨면 뒤 작업도 기다린다
        }
        this.syncArrays();
        any = any || changed;
      }
      if (any && this.onchange) this.onchange();
    }
    /** 배열 부모의 상태: 하위가 하나라도 대기·실행이면 B(시작됨) 또는 Q, 모두 끝나면 F. */
    syncArrays() {
      this.jobs.forEach(function (j) {
        if (!j.array) return;
        var s = j.subjobs, any = function (st) { return s.some(function (x) { return x.state === st; }); };
        var next = s.every(function (x) { return x.state === 'F'; }) ? 'F' : any('R') || any('F') ? 'B' : 'Q';
        if (next !== j.state) { j.state = next; if (next === 'B' && !j.stime) j.stime = Math.min.apply(null, s.filter(function (x) { return x.stime; }).map(function (x) { return x.stime; })); if (next === 'F') { j.ftime = Math.max.apply(null, s.map(function (x) { return x.ftime; })); j.exit = s.some(function (x) { return x.exit; }) ? 1 : 0; } }
      });
    }
    async start(j, t, free) {
      j.nodes = free.slice(0, j.select).map(function (n) { n.job = j; return n.name; });
      j.state = 'R'; j.stime = t; j.comment = 'Job run at ' + new Date(t).toString().slice(0, 24) + ' on (' + j.nodes.map(function (n) { return n + ':ncpus=' + j.ncpus; }).join('+') + ')';
      j.resid = ++this.resid;
      if (j.interactive || !this.runner) { j.end = t + j.walltime * 1000; return; }
      var res;
      this.inRunner = true;
      try { res = await this.runner(j); } catch (e) { res = { chunks: [], err: '(연습 안내) 작업 스크립트를 실행하지 못했습니다: ' + (e && e.message || e) + '\n', exit: 1, vtime: 0, killed: false, apps: [] }; }
      finally { this.inRunner = false; }
      j.res = res;
      j.end = t + (res.killed ? j.walltime : Math.max(MINRUN, Math.min(res.vtime, j.walltime))) * 1000;
    }
    async finish(j, t, deleted) {
      if (j.state !== 'R') return;
      this.nodes.forEach(function (n) { if (n.job === j) n.job = null; });
      this.lastFree = Math.max(this.lastFree, t);
      j.state = 'F'; j.ftime = t;
      var elapsed = (t - j.stime) / 1000, res = j.res;
      if (!res) { j.exit = deleted ? 271 : 0; return; }
      var complete = !deleted || elapsed >= res.vtime;
      var out = res.chunks.filter(function (c) { return complete || c.t <= elapsed; }).map(function (c) { return c.s; }).join('');
      var err = complete ? res.err : '';
      if (res.killed && complete) err += '=>> PBS: job killed: walltime ' + j.walltime + ' exceeded limit ' + j.walltime + '\n';
      j.exit = (deleted && !complete) || res.killed ? 271 : res.exit;
      j.deleted = !!deleted;
      var files = j.join === 'oe' ? [[j.oPath, out + err]] : j.join === 'eo' ? [[j.ePath, err + out]] : [[j.oPath, out], [j.ePath, err]];
      for (var i = 0; i < files.length; i++) {
        try { if (this.fs) await this.fs.writeFile(files[i][0], files[i][1]); }
        catch (e) { j.comment = 'Unable to copy file to ' + files[i][0]; }
      }
    }
    /** 반환 {ok} 또는 {error}. 배열 부모를 지우면 하위 작업도 모두 지운다. */
    async del(idstr, user) {
      await this.tick();
      var j = this.find(idstr), id = j ? this.jobId(j) : (/^\d+$/.test(idstr) ? idstr + '.' + this.server : idstr);
      if (!j) return { error: 'qdel: Unknown Job Id ' + id };
      if (j.user !== user) return { error: 'qdel: Unauthorized Request  ' + id };
      if (j.state === 'F') return { error: 'qdel: Job has finished ' + id };
      var targets = j.array ? j.subjobs : [j];
      for (var i = 0; i < targets.length; i++) {
        var x = targets[i];
        if (x.state === 'Q') { x.state = 'F'; x.ftime = this.now(); x.exit = 271; x.deleted = true; x.comment = 'Job deleted by ' + user; }
        else if (x.state === 'R') await this.finish(x, this.now(), true);
      }
      this.syncArrays();
      await this.tick();
      if (this.onchange) this.onchange();
      return { ok: true };
    }
    /** 대화형 작업(qsub -I)을 세션 종료로 끝낸다. */
    async endInteractive(j) { if (j.state === 'R') { await this.finish(j, this.now(), false); await this.tick(); if (this.onchange) this.onchange(); } }

    used(j, now) { return j.state === 'R' ? (now - j.stime) / 1000 : j.state === 'F' && j.stime ? (j.ftime - j.stime) / 1000 : 0; }
    /** o: {x(끝난 작업 포함), t(배열 하위 작업 펼치기), user, ids:[...], f, a} → {out, err, code} */
    qstat(o) {
      var self = this, now = this.now(), err = '', code = 0, list;
      if (o.ids && o.ids.length) {
        list = [];
        o.ids.forEach(function (id) {
          var j = self.find(id), full = j ? self.jobId(j) : (/^\d+$/.test(id) ? id + '.' + self.server : id);
          if (!j) { err += 'qstat: Unknown Job Id ' + full + '\n'; code = 153; }
          else if (j.state === 'F' && !o.x) { err += 'qstat: ' + full + ' Job has finished, use -x or -H to obtain historical job information\n'; code = 35; }
          else { list.push(j); if (o.t && j.array) list = list.concat(j.subjobs); }
        });
      } else {
        list = [];
        this.jobs.forEach(function (j) {
          if ((o.x || j.state !== 'F') && (!o.user || j.user === o.user)) list.push(j);
          if (o.t && j.array) j.subjobs.forEach(function (s) { if (o.x || s.state !== 'F') list.push(s); });
        });
      }
      var out = '';
      if (o.f) out = list.map(function (j) { return self.full(j, now); }).join('\n');
      else if (list.length && o.a) {
        out = '\n' + this.server + ': \n' + '                                                            Req\'d  Req\'d   Elap\n' +
          'Job ID          Username Queue    Jobname    SessID NDS TSK Memory Time  S Time\n' +
          '--------------- -------- -------- ---------- ------ --- --- ------ ----- - -----\n' +
          list.map(function (j) {
            return padEnd(self.jobId(j).slice(0, 15), 15) + ' ' + padEnd(j.user.slice(0, 8), 8) + ' ' + padEnd(j.queue.slice(0, 8), 8) + ' ' + padEnd(j.name.slice(0, 10), 10) + ' ' +
              padStart(j.state === 'Q' || j.array ? '--' : j.session, 6) + ' ' + padStart(j.select, 3) + ' ' + padStart(j.select * j.ncpus, 3) + ' ' + padStart(j.mem || '--', 6) + ' ' + hms(j.walltime).slice(0, 5) + ' ' + j.state + ' ' + (j.state === 'Q' || j.array ? '  -- ' : hms(self.used(j, now)).slice(0, 5)) + '\n';
          }).join('');
      } else if (list.length) {
        out = 'Job ID          Name        User     Time Use S Queue\n--------------- ----------- -------- -------- - ------\n' +
          list.map(function (j) { return padEnd(self.jobId(j).slice(0, 15), 15) + ' ' + padEnd(j.name.slice(0, 11), 11) + ' ' + padEnd(j.user.slice(0, 8), 8) + ' ' + padStart(j.state === 'Q' || j.array ? '00:00:00' : hms(self.used(j, now)), 8) + ' ' + j.state + ' ' + j.queue + '\n'; }).join('');
      }
      return { out: out, err: err, code: code };
    }
    full(j, now) {
      var L = ['Job Id: ' + this.jobId(j)], add = function (k, v) { L.push('    ' + k + ' = ' + v); };
      add('Job_Name', j.name); add('Job_Owner', j.user + '@' + j.host);
      if (j.state !== 'Q' && !j.array) { add('resources_used.cput', hms(this.used(j, now))); add('resources_used.ncpus', j.select * j.ncpus); add('resources_used.walltime', hms(this.used(j, now))); }
      add('job_state', j.state); add('queue', j.queue); add('server', this.server);
      if (j.array) { add('array', 'True'); add('array_indices_submitted', j.array); add('array_indices_remaining', j.subjobs.filter(function (s) { return s.state === 'Q'; }).map(function (s) { return s.index; }).join(',') || '-'); }
      if (j.parent) add('array_index', j.index);
      add('ctime', new Date(j.qtime).toString().slice(0, 24));
      add('Error_Path', j.host + ':' + j.ePath);
      if (j.nodes && j.nodes.length) { add('exec_host', j.nodes.map(function (n) { return n + '/0*' + j.ncpus; }).join('+')); add('exec_vnode', j.nodes.map(function (n) { return '(' + n + ':ncpus=' + j.ncpus + ')'; }).join('+')); }
      add('Join_Path', j.join || 'n'); add('Output_Path', j.host + ':' + j.oPath); add('qtime', new Date(j.qtime).toString().slice(0, 24));
      if (j.mem) add('Resource_List.mem', j.mem);
      add('Resource_List.ncpus', j.select * j.ncpus); add('Resource_List.nodect', j.select); add('Resource_List.place', 'scatter');
      add('Resource_List.select', j.select + ':ncpus=' + j.ncpus + (j.mpiprocs !== j.ncpus ? ':mpiprocs=' + j.mpiprocs : '') + (j.ompthreads ? ':ompthreads=' + j.ompthreads : '') + (j.mem ? ':mem=' + j.mem : ''));
      add('Resource_List.walltime', hms(j.walltime));
      if (j.stime) add('stime', new Date(j.stime).toString().slice(0, 24));
      if (j.state !== 'Q' && !j.array) add('session_id', j.session);
      add('Variable_List', 'PBS_O_HOME=' + j.home + ',PBS_O_LOGNAME=' + j.user + ',PBS_O_WORKDIR=' + j.workdir + ',PBS_O_HOST=' + j.host + ',PBS_O_QUEUE=' + j.queue);
      if (j.comment) add('comment', j.comment);
      if (j.state === 'F') { add('Exit_status', j.exit); }
      add('Submit_arguments', j.scriptName || '-I');
      return L.join('\n') + '\n';
    }
    qstatQueues() {
      var self = this, all = this.runnable(), out = 'Queue              Max   Tot Ena Str   Que   Run   Hld   Wat   Trn   Ext Type\n---------------- ----- ----- --- --- ----- ----- ----- ----- ----- ----- ----\n';
      Object.keys(this.queues).forEach(function (q) {
        var que = all.filter(function (j) { return j.queue === q && j.state === 'Q'; }).length, run = all.filter(function (j) { return j.queue === q && j.state === 'R'; }).length;
        out += padEnd(q, 16) + ' ' + padStart(0, 5) + ' ' + padStart(que + run, 5) + ' yes yes ' + padStart(que, 5) + ' ' + padStart(run, 5) + ' ' + padStart(0, 5) + ' ' + padStart(0, 5) + ' ' + padStart(0, 5) + ' ' + padStart(0, 5) + ' Exec\n';
      });
      return out;
    }
    queueLimits() {
      var self = this, all = this.runnable(), out = 'Queue            Memory CPU Time Walltime Node   Run   Que   Lm  State\n---------------- ------ -------- -------- ---- ----- ----- ----  -----\n';
      Object.keys(this.queues).forEach(function (q) {
        var d = self.queues[q], que = all.filter(function (j) { return j.queue === q && j.state === 'Q'; }).length, run = all.filter(function (j) { return j.queue === q && j.state === 'R'; }).length;
        out += padEnd(q, 16) + ' ' + padStart('--', 6) + ' ' + padStart('--', 8) + ' ' + hms(d.maxWall) + ' ' + padStart(d.maxNodes, 4) + ' ' + padStart(run, 5) + ' ' + padStart(que, 5) + ' ' + padStart('--', 4) + '   E R\n';
      });
      return '\nserver: ' + this.server + '\n\n' + out;
    }
    pbsnodes(names) {
      var self = this, list = this.nodes.filter(function (n) { return names.length ? names.indexOf(n.name) >= 0 : true; }).slice(0, names.length ? 72 : 4);
      return list.map(function (n) {
        var j = n.job;
        return n.name + '\n     Mom = ' + self.mom + '\n     ntype = PBS\n     state = ' + (j ? 'job-exclusive' : 'free') + '\n     pcpus = ' + self.coresPerNode +
          (j ? '\n     jobs = ' + self.jobId(j) + '/0' : '') + '\n     resources_available.arch = XT\n     resources_available.mem = ' + self.memPerNode + 'gb\n     resources_available.ncpus = ' + self.coresPerNode +
          '\n     resources_assigned.ncpus = ' + (j ? j.ncpus : 0) + '\n';
      }).join('\n') + (names.length ? '' : '\n(연습 안내) 노드 ' + this.nodes.length + '대 중 앞의 4대만 보여 줍니다.\n');
    }
    /** ALPS 상태(apstat). 실행 중인 작업의 예약과, 지금 돌고 있는 aprun 응용을 보여 준다. 교재 3.4의 표 모양. */
    apstat(opt, user) {
      var self = this, now = this.now(), run = this.runnable().filter(function (j) { return j.state === 'R'; }), apps = [];
      run.forEach(function (j) {
        var el = (now - j.stime) / 1000;
        ((j.res && j.res.apps) || j.liveApps || []).forEach(function (a) { if (a.live || (a.v0 <= el && el < Math.max(a.v1, a.v0 + MINRUN))) apps.push({ a: a, j: j, age: Math.max(0, el - a.v0) }); });
      });
      if (user) apps = apps.filter(function (x) { return x.j.user === user; });
      if (opt === 'r') {
        if (!run.length) return 'No resource reservations are present\n';
        return '  ResId    ApId From      Arch   PEs N d Memory State\n' + run.map(function (j) { return padStart(j.resid, 7) + ' ' + padStart(self.apid + 1, 7) + ' batch:' + padEnd(j.seq, 6) + ' XT ' + padStart(j.select * j.ncpus, 5) + ' ' + j.ncpus + ' 1 ' + padStart(1024, 6) + ' conf' + '\n'; }).join('');
      }
      if (!apps.length) return 'No placed applications are present\n';
      return 'Apid    ResId  User   PEs Nodes Age     State Command\n' + apps.map(function (x) {
        return padEnd(x.a.apid, 7) + ' ' + padEnd(x.j.resid, 6) + ' ' + padEnd(x.j.user.slice(0, 6), 6) + ' ' + padStart(x.a.pes, 3) + ' ' + padStart(x.a.nodes, 5) + ' ' + padEnd(Math.floor(x.age / 3600) + 'h' + pad2(Math.floor(x.age % 3600 / 60)) + 'm', 7) + ' ' + (x.a.killed ? 'exit ' : 'run  ') + ' ' + x.a.cmd + '\n';
      }).join('');
    }
    /** apkill apid: 그 응용을 끝냈다고 표시한다(작업 스크립트의 다음 줄은 이미 실행된 상태라 기록만 바꾼다). */
    apkill(apid) {
      var hit = null;
      this.runnable().forEach(function (j) { ((j.res && j.res.apps) || j.liveApps || []).forEach(function (a) { if (String(a.apid) === String(apid) && j.state === 'R') hit = a; }); });
      if (!hit) return { error: 'apkill: Application ' + apid + ' not found' };
      hit.killed = true; hit.v1 = 0; return { ok: true };
    }
    counts() { var q = 0, r = 0; this.runnable().forEach(function (j) { if (j.state === 'Q') q++; else if (j.state === 'R') r++; }); return { queued: q, running: r, total: this.jobs.length }; }
  }
  H.Cluster = Cluster;
  H.pbs = { hms: hms, parseWall: parseWall, parseMem: parseMem, directives: directives, parseQsubArgs: parseQsubArgs, arrayRange: arrayRange, DEFAULTS: DEFAULTS };
})(typeof window !== 'undefined' ? window : globalThis);
