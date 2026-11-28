/* 사용 모의(hpc-training 0.14.0, D039) — 리눅스 CLI·PBS·ALPS 체험 엔진.
   - 처음부터 로그인 노드(login01)에 접속한 셸이다. VPN·세션 창·비밀번호·OTP 단계는 없다.
   - 셸 문법과 기본 리눅스 명령은 just-bash(vendor/just-bash.js)가 맡고, 이 파일이 교재(사용 교육 2·3장)에 나오는 명령을 얹는다:
     ls -l(권한 표시), tar, ps/top/free, &·jobs·fg·bg·kill·pkill·nohup, module, gcc/mpicc, python3(간이), vi/nano(편집 창),
     qsub/qstat/qdel/pbsnodes, aprun/apstat/apkill, scp/rsync/ssh 안내, sim-wait(가상 시간).
   - 파일은 엔진 저장소(files·dirs·meta) 하나뿐이다. SFTP 칸·편집 창·just-bash가 모두 이것을 쓴다(engineFs).
   - hpc-remote-sim 0.1.1의 session.js(HPC 명령·작업 실행기)를 옮겨 와 고쳤다(D039).
   학습자 파일은 이 탭의 메모리에만 있고 어디에도 보내지 않는다(F40). */
(function (global) {
  'use strict';
  const H = global.HPCTraining = global.HPCTraining || {};
  if (typeof module !== 'undefined' && typeof require === 'function' && !H.Cluster) require('./cli-cluster.js');
  if (typeof module !== 'undefined' && typeof require === 'function' && !H.Events) require('./events.js');
  const VERSION = '0.16.4';
  const USER = 'user01', HOME = '/home/user01', SCRATCH = '/scratch/user01', HOST = 'hpc.example.ac.kr', LOGIN = 'login01';
  const MAX_TABS = 4, MAX_FILES = 400, MAX_BYTES = 2 * 1048576, FILE_CHARS = 64000;
  const LIMITS = Object.freeze({ maxCommandCount: 20000, maxLoopIterations: 2000, maxCallDepth: 50, maxExecutionTimeMs: 4000, maxOutputSize: 1048576, maxSourceBytes: 65536, maxFileSystemBytes: 4194304 });
  const clean = s => String(s).replace(/[\x00-\x08\x0b-\x1f\x7f-\x9f]/g, '');
  const MARK = /\u0001HPC:([\d.]+)\u0001/g, mark = n => '\u0001HPC:' + n + '\u0001';
  const ok = out => ({ stdout: out || '', stderr: '', exitCode: 0 });
  const fail = (err, code) => ({ stdout: '', stderr: err, exitCode: code === undefined ? 1 : code });
  const shq = s => /^[A-Za-z0-9_\/.:=@%+,-]+$/.test(s) ? s : "'" + String(s).replace(/'/g, "'\\''") + "'";
  const norm = (p, cwd = '/') => { const out = []; for (const x of (String(p).startsWith('/') ? String(p) : cwd + '/' + p).split('/')) { if (x === '..') out.pop(); else if (x && x !== '.') out.push(x); } return '/' + out.join('/'); };
  const hint = s => '(연습 안내) ' + s + '\n';
  const joinOut = (a, b) => a + (a && b && !a.endsWith('\n') ? '\n' : '') + b;
  /* 0.16.6: 따옴표·주석 밖의 구분자( ; | || && & 줄바꿈 )로 나눈다. 돌려주는 값: [{text, sep}] (sep 은 그 조각 뒤의 구분자). */
  const shellParts = line => {
    const out = []; let cur = '', q = '', i = 0; const s = String(line);
    const push = sep => { out.push({ text: cur, sep }); cur = ''; };
    while (i < s.length) {
      const ch = s[i];
      if (q) { cur += ch; if (ch === '\\' && q === '"' && i + 1 < s.length) cur += s[++i]; else if (ch === q) q = ''; i++; continue; }
      if (ch === '\\' && i + 1 < s.length) { cur += ch + s[i + 1]; i += 2; continue; }
      if (ch === "'" || ch === '"') { q = ch; cur += ch; i++; continue; }
      if (ch === '#' && (!cur || /\s$/.test(cur))) { while (i < s.length && s[i] !== '\n') cur += s[i++]; continue; }
      const two = s.substr(i, 2);
      if (two === '||' || two === '&&' || two === ';;' || two === '|&') { push(two); i += 2; continue; }
      if (ch === ';' || ch === '|' || ch === '\n' || (ch === '&' && s[i - 1] !== '>' && s[i + 1] !== '>')) { push(ch); i++; continue; }
      cur += ch; i++;
    }
    push(''); return out;
  };
  /* 한 줄에 ; 로 이어 쓴 명령을 하나씩 실행하게 나눈다 — 오류(표준에러)가 그 명령 바로 뒤에 나오게(전에는 줄 끝에 모였다).
     제어문·묶음·명령 치환·여기 문서가 든 줄은 나누지 않는다. */
  const splitList = line => {
    const whole = [{ op: ';', text: line }];
    // 따옴표 안의 괄호는 세지 않는다(큰따옴표 안에 $·` 가 있으면 따옴표로 보지 않아 나누지 않는다).
    if (/[`({]|<<|\n|\\$/.test(line.replace(/'[^']*'|"(?:[^"\\`$]|\\.)*"/g, '')) || !/;|&&|\|\|/.test(line)) return whole;
    const out = []; let cur = '', op = ';';
    for (const p of shellParts(line)) {
      cur += p.text;
      if (p.sep === ';' || p.sep === '&&' || p.sep === '||' || p.sep === '') { if (cur.trim()) out.push({ op, text: cur }); else if (p.sep === '&&' || p.sep === '||' || op !== ';') return whole; cur = ''; op = p.sep || ';'; }
      else if (p.sep === ';;' || p.sep === '&') return whole; else cur += p.sep;
    }
    if (out.some(x => /^\s*(for|while|until|if|then|else|elif|fi|do|done|case|esac|select|function|time|!)(\s|$)/.test(x.text))) return whole;
    return out.length ? out : whole;
  };
  /* ls 의 출력이 파이프나 파일로 가면 실제처럼 한 줄에 하나씩(-1). 화면으로 가면 여러 칸.
     명령 치환 $(ls | …)·` `·한 줄 반복문(do ls | …) 안의 ls 도 본다. 표준에러만 돌린 것(2>)은 화면 출력으로 본다. */
  const lsPipe = src => {
    if (!/(^|[\s;|&(`])(ls|ll)(\s|$)/.test(src)) return src;
    return shellParts(src).map(p => {
      const m = /^((?:.*(?:\$\(|`|[({]|(?:^|\s)(?:do|then|else)\s))?\s*)(ls|ll)(?=\s|$)/.exec(p.text); if (!m) return p.text + p.sep;
      const rest = p.text.slice(m[0].length).replace(/'[^']*'|"[^"]*"/g, ''), piped = p.sep === '|' || p.sep === '|&' || /(^|[^0-9&>])>|(^|\s)1>/.test(rest);
      return (piped ? m[0] + ' -1' + p.text.slice(m[0].length) : p.text) + p.sep;
    }).join('');
  };
  const PY_LINE = /^\s*(def \w+\(.*\)\s*:|import \w+|from \w+ import|print\(|class \w+.*:|\w+\s*<-\s|library\()/;
  // 교재 2.5의 module avail 출력과 같은 목록(교육용 가상값).
  // 0.16.0(D043, 교재 4.1): Python·R은 개인화 모듈 superfarm(~/modulefiles)으로 쓴다 — module use ~/modulefiles → module load superfarm.
  // 불러오면 python3·Rscript가 /opt/envs/superfarm/bin 의 것이 되고, 브라우저 안 Pyodide·webR로 진짜 실행된다.
  const MODULES = Object.freeze(['gcc/11.3.0', 'gcc/12.2.0', 'intel/2023.1', 'openmpi/4.1.5']);
  const MODDIR = HOME + '/modulefiles', SF_BIN = '/opt/envs/superfarm/bin';
  const SHARED = '/data/shared/datasets/iris_large', HUGE = 10 * 1073741824;
  const RT_VERSION = { python: '3.14.2', r: '4.6.0' };
  const COMPILER_FAMILY = ['gcc', 'intel'];
  /* 모의 실행 파일. mpi: MPI 라이브러리(libmpi.so.40)가 필요한지, sec: 1회 실행의 가상 시간, mem: 프로세스당 메모리(GB), out: 출력(랭크 0만). */
  const PROGRAMS = Object.freeze({
    my_sim: { mpi: true, sec: 240, mem: 3, about: '교재 3.2 예제 시뮬레이션' },
    my_mpi_app: { mpi: true, sec: 300, mem: 2, about: '교재 3.3 순수 MPI 예제' },
    my_omp_app: { mpi: false, omp: true, sec: 180, mem: 8, about: '교재 3.3 OpenMP 예제' },
    my_hybrid_app: { mpi: true, omp: true, sec: 360, mem: 16, about: '교재 3.3 하이브리드 예제' },
    my_serial_app: { mpi: false, sec: 120, mem: 2, about: '직렬 예제' },
    test_bin: { mpi: false, sec: 20, mem: 1, about: '교재 3.4 대화형 시험 예제' },
    big_mem_app: { mpi: true, sec: 200, mem: 8, about: '메모리를 많이 쓰는 예제(교재 3.5 오류 2)' },
    long_sim: { mpi: false, sec: 86000, mem: 2, about: '오래 도는 예제(M3-3에서 미리 제출해 둔 작업)' }
  });
  /* 모의 python3의 print 안 숫자 계산식(QA 2026-11-26: python3 -c "print(1+1)" 이 1+1 을 냈다). 숫자와 + - * / // % ** 괄호만 계산하고,
     그 밖(변수·함수)은 글자 그대로 둔다. 파이썬처럼 / 는 실수(4/2 → 2.0), // 는 내림 나눗셈, % 는 나누는 수의 부호를 따른다. */
  const pyArith = src => {
    const s = String(src); if (!/^[\d\s+\-*\/%().]+$/.test(s) || !/\d/.test(s)) return s;
    const t = s.match(/\d+\.\d*|\.\d+|\d+|\*\*|\/\/|[+\-*\/%()]/g) || []; if (t.join('') !== s.replace(/\s+/g, '')) return s;
    let i = 0, real = false;
    const atom = () => { const x = t[i++]; if (x === '(') { const v = sum(); if (t[i++] !== ')') throw 0; return v; } if (x === '-') return -pow(); if (x === '+') return pow(); if (x === undefined || !/^[\d.]/.test(x)) throw 0; if (x.includes('.')) real = true; return Number(x); };
    const pow = () => { const b = atom(); if (t[i] === '**') { i++; const e = pow(); if (e < 0) real = true; return Math.pow(b, e); } return b; };
    const mul = () => { let v = pow(); while (['*', '/', '//', '%'].includes(t[i])) { const op = t[i++], r = pow(); if (op !== '*' && r === 0) throw 0; if (op === '*') v *= r; else if (op === '/') { v /= r; real = true; } else if (op === '//') v = Math.floor(v / r); else v = v - r * Math.floor(v / r); } return v; };
    const sum = () => { let v = mul(); while (t[i] === '+' || t[i] === '-') { const op = t[i++], r = mul(); v = op === '+' ? v + r : v - r; } return v; };
    try { const v = sum(); if (i !== t.length || !isFinite(v)) return s; return real ? (Number.isInteger(v) ? v.toFixed(1) : String(Number(v.toPrecision(15)))) : String(v); } catch (_) { return s; }
  };
  const BIN_HEADER = '#!/bin/hpc-sim-binary\n# 모의 실행 파일입니다(실제 프로그램이 아닙니다). 실행하면 정해진 연습 출력을 냅니다.\n';
  const binaryText = (name, needs) => BIN_HEADER + '__hpc_prog ' + name + ' ' + (needs.join(',') || '-') + ' "$@"\n';

  /* ── 처음 파일(교재에 나오는 이름 그대로) ── */
  const SIM_LOG = ['[2026-11-20 09:00:01] INFO  Start simulation case01', '[2026-11-20 09:00:05] INFO  Step 1/5 mesh loaded', '[2026-11-20 09:03:12] INFO  Step 2/5 solver initialized',
    '[2026-11-20 09:07:40] WARN  residual not decreasing', '[2026-11-20 09:07:41] ERROR Solver diverged at iteration 152', '[2026-11-20 09:08:02] INFO  Step 3/5 restart from checkpoint',
    '[2026-11-20 09:15:30] INFO  Step 4/5 time step 0.01', '[2026-11-20 09:22:10] ERROR Output directory not writable: /scratch/user01/old', '[2026-11-20 09:22:11] INFO  Step 5/5 writing results',
    '[2026-11-20 09:25:00] INFO  Finished with 2 errors'].join('\n') + '\n';
  const BASHRC = '# .bashrc — 로그인할 때마다 읽는 셸 초기화 파일\n# 고친 뒤에는 source ~/.bashrc 로 지금 셸에 바로 적용합니다.\nexport SCRATCH=/scratch/user01\nalias ll=\'ls -l\'\n';
  const JOB_BASIC = '#!/bin/bash\n#PBS -N sim_case01                   # 작업 이름 지정\n#PBS -q normal                       # 제출할 큐(Queue) 지정\n#PBS -l select=1:ncpus=64:mpiprocs=64 # 1노드, 노드당 64코어, MPI 64프로세스 요청\n#PBS -l walltime=01:00:00            # 최대 실행 시간(시:분:초)\n#PBS -o sim_case01.out               # 표준 출력 로그 파일명\n#PBS -e sim_case01.err               # 표준 에러 로그 파일명\n\ncd $PBS_O_WORKDIR                    # qsub을 실행한 작업 폴더로 이동\nmodule load gcc/12.2.0 openmpi/4.1.5 # 실행에 필요한 모듈 로드\naprun -n 64 -N 64 ./my_sim > run.log # ALPS로 계산 노드에 병렬 실행\n';
  const JOB_OMP = '#!/bin/bash\n#PBS -N omp_test\n#PBS -q debug\n#PBS -l select=1:ncpus=64:mpiprocs=1:ompthreads=16 # 1노드 내 1프로세스·16스레드\n#PBS -l walltime=00:20:00\n\ncd $PBS_O_WORKDIR\nexport OMP_NUM_THREADS=16            # OpenMP 스레드 수 = aprun -d 값과 일치\naprun -n 1 -d 16 ./my_omp_app        # 직렬 작업이면 aprun -n 1 ./my_serial_app\n';
  const JOB_MPI = '#!/bin/bash\n#PBS -N mpi_run\n#PBS -q normal\n#PBS -l select=2:ncpus=64:mpiprocs=64 # 2노드 × 노드당 64 MPI 프로세스\n#PBS -l walltime=02:00:00\n\ncd $PBS_O_WORKDIR\naprun -n 128 -N 64 -j 1 ./my_mpi_app # 총 128개, 노드당 64개, 물리코어 1:1(-j 1)\n';
  const JOB_HYBRID = '#!/bin/bash\n#PBS -N hybrid_run\n#PBS -q normal\n#PBS -l select=2:ncpus=64:mpiprocs=2:ompthreads=32 # 2노드, 노드당 2 MPI × 32 스레드\n#PBS -l walltime=04:00:00\n\ncd $PBS_O_WORKDIR\nexport OMP_NUM_THREADS=32\naprun -n 4 -N 2 -S 1 -d 32 -cc depth ./my_hybrid_app # 소켓당 1 MPI(-S 1), 코어 고정(-cc depth)\n';
  const JOB_ARRAY = '#!/bin/bash\n#PBS -N param_sweep\n#PBS -q normal\n#PBS -J 1-5                          # 1번부터 5번까지 5개 하위 작업 동시 생성\n#PBS -l select=1:ncpus=64:mpiprocs=64\n#PBS -l walltime=01:00:00\n\ncd $PBS_O_WORKDIR\naprun -n 64 -N 64 ./my_sim input_${PBS_ARRAY_INDEX}.dat > out_${PBS_ARRAY_INDEX}.log\n';
  // 교재 3.5 오류 사례용(일부러 틀린 견본): 모듈 누락, 자원보다 큰 aprun, 메모리 초과, 시간 초과.
  const JOB_BROKEN = {
    'fix_module.pbs': '#!/bin/bash\n#PBS -N fix_module\n#PBS -q debug\n#PBS -l select=1:ncpus=64:mpiprocs=64\n#PBS -l walltime=00:20:00\n#PBS -o fix_module.out\n#PBS -e fix_module.err\n\ncd $PBS_O_WORKDIR\naprun -n 64 -N 64 ./build/my_sim > run_module.log\n',
    'fix_claim.pbs': '#!/bin/bash\n#PBS -N fix_claim\n#PBS -q debug\n#PBS -l select=1:ncpus=64:mpiprocs=64\n#PBS -l walltime=00:20:00\n#PBS -o fix_claim.out\n#PBS -e fix_claim.err\n\ncd $PBS_O_WORKDIR\nmodule load gcc/12.2.0 openmpi/4.1.5\naprun -n 128 -N 64 ./my_mpi_app > run_claim.log\n',
    'fix_mem.pbs': '#!/bin/bash\n#PBS -N fix_mem\n#PBS -q debug\n#PBS -l select=1:ncpus=64:mpiprocs=64\n#PBS -l walltime=00:20:00\n#PBS -o fix_mem.out\n#PBS -e fix_mem.err\n\ncd $PBS_O_WORKDIR\nmodule load gcc/12.2.0 openmpi/4.1.5\naprun -n 64 -N 64 ./big_mem_app > run_mem.log\n',
    'fix_wall.pbs': '#!/bin/bash\n#PBS -N fix_wall\n#PBS -q debug\n#PBS -l select=1:ncpus=64:mpiprocs=64\n#PBS -l walltime=00:01:00\n#PBS -o fix_wall.out\n#PBS -e fix_wall.err\n\ncd $PBS_O_WORKDIR\nmodule load gcc/12.2.0 openmpi/4.1.5\naprun -n 64 -N 64 ./my_sim > run_wall.log\n'
  };
  const MAIN_C = '#include <stdio.h>\n#include <mpi.h>\n#include <omp.h>\n\nint main(int argc, char **argv) {\n    int rank, size;\n    MPI_Init(&argc, &argv);\n    MPI_Comm_rank(MPI_COMM_WORLD, &rank);\n    MPI_Comm_size(MPI_COMM_WORLD, &size);\n    printf("Hello from rank %d of %d\\n", rank, size);\n    MPI_Finalize();\n    return 0;\n}\n';
  const PREP_PY = '# prep.py — 입력 자료를 준비하는 예제(시간이 조금 걸립니다)\nimport time\n\nprint("Preparing input data...")\nfor i in range(3):\n    time.sleep(60)\n    print("chunk", i + 1, "done")\nprint("Done: input.dat ready")\n';
  const RUN_SH = '#!/bin/bash\n# run.sh — 실행 권한(chmod +x)을 주어야 ./run.sh 로 실행됩니다.\necho "Run started on $(hostname)"\necho "Working directory: $(pwd)"\necho "Run finished"\n';
  const BUILD_SH = '#!/bin/bash                              # 셔뱅(Shebang): bash 셸로 실행\nWORK_DIR="/scratch/user01/sim_2026"      # 변수 선언 (= 앞뒤 공백 금지)\n\nmodule load gcc/12.2.0 openmpi/4.1.5     # 컴파일 환경 로드\nmpicc -O3 -fopenmp main.c -o my_sim      # 최적화(-O3) + OpenMP 활성화 빌드\n\nfor i in 1 2 3; do                       # 반복문으로 케이스 폴더 자동 생성\n  mkdir -p "${WORK_DIR}/case0${i}"\n  echo "Prepared case0${i}"\ndone\n';

  /* ── 파일 시스템(엔진 저장소 위, just-bash IFileSystem) ── */
  const fsError = (code, op, p, msg) => { const e = Error(code + ': ' + msg + ', ' + op + " '" + p + "'"); e.code = code; return e; };
  const bytes = s => new TextEncoder().encode(String(s)).length;
  function text(s) {
    s = String(s ?? ''); let high = false;
    for (let i = 0; i < s.length; i++) { const c = s.charCodeAt(i); if (c > 255) return s; if (c > 127) high = true; }
    if (!high) return s;
    try { return new TextDecoder('utf-8', { fatal: true }).decode(Uint8Array.from(s, ch => ch.charCodeAt(0))); } catch (_) { return s; }
  }
  function engineFs(e) {
    const isDir = p => e.dirs.has(p), isFile = p => p in e.files;
    const when = p => new Date(Date.UTC(2026, 10, 23, 0, 9 * 60 + (e.mtimes[p] || 0)));
    const stat = async p => {
      p = norm(p);
      if (p === '/dev/null') return { isFile: true, isDirectory: false, isSymbolicLink: false, mode: 0o666, size: 0, mtime: when(p) };
      if (isDir(p)) return { isFile: false, isDirectory: true, isSymbolicLink: false, mode: e.mode(p), size: 4096, mtime: when(p) };
      // 0.16.0: 공용 저장소의 「10GB」 파일은 화면(ls·SFTP)에만 크게 보이고, 셸 명령(head 등)에는 실제 글자 크기를 준다(just-bash 입력 상한).
      if (isFile(p)) return { isFile: true, isDirectory: false, isSymbolicLink: false, mode: e.mode(p), size: e.meta[p] && e.meta[p].huge ? bytes(e.files[p]) : e.size(p), mtime: when(p) };
      throw fsError('ENOENT', 'stat', p, 'no such file or directory');
    };
    const writeCheck = (p, op) => {
      if (isDir(p)) throw fsError('EISDIR', op, p, 'illegal operation on a directory');
      if (!e.writable(p)) throw fsError('EACCES', op, p, 'permission denied');
      if (!isDir(e.parent(p))) throw fsError('ENOENT', op, p, 'no such file or directory');
    };
    const write = (p, value, append, op) => {
      p = norm(p); if (p === '/dev/null') return;
      if (p.startsWith('/var/spool/pbs/')) { e.files[p] = String(value); return; }
      writeCheck(p, op);
      const next = (append ? (e.files[p] || '') : '') + value;
      if (!append && e.files[p] === next && !e.meta[p]?.kind) return;
      e.put(p, next, { keepMode: true });
    };
    const read = async p => {
      p = norm(p); if (p === '/dev/null') return '';
      if (isDir(p)) throw fsError('EISDIR', 'read', p, 'illegal operation on a directory');
      if (!isFile(p)) throw fsError('ENOENT', 'open', p, 'no such file or directory');
      return e.files[p];
    };
    const fs = {
      readFile: read,
      readFileBuffer: async p => new TextEncoder().encode(await read(p)),
      writeFile: async (p, c) => write(p, typeof c === 'string' ? text(c) : new TextDecoder().decode(c), false, 'open'),
      appendFile: async (p, c) => write(p, typeof c === 'string' ? text(c) : new TextDecoder().decode(c), true, 'open'),
      exists: async p => { p = norm(p); return p === '/dev/null' || isDir(p) || isFile(p); },
      stat, lstat: stat,
      mkdir: async (p, o = {}) => {
        p = norm(p); if (isDir(p)) { if (o.recursive) return; throw fsError('EEXIST', 'mkdir', p, 'file already exists'); }
        if (isFile(p)) throw fsError('EEXIST', 'mkdir', p, 'file already exists');
        if (!e.writable(p) && !p.startsWith('/var/spool/pbs')) throw fsError('EACCES', 'mkdir', p, 'permission denied');
        if (!isDir(e.parent(p))) { if (!o.recursive) throw fsError('ENOENT', 'mkdir', p, 'no such file or directory'); await fs.mkdir(e.parent(p), o); }
        e.dirs.add(p); e.mtimes[p] = ++e.clock;
      },
      readdir: async p => {
        p = norm(p); if (!isDir(p)) throw fsError(isFile(p) ? 'ENOTDIR' : 'ENOENT', 'scandir', p, isFile(p) ? 'not a directory' : 'no such file or directory');
        return e.children(p);
      },
      rm: async (p, o = {}) => {
        p = norm(p); if (!isDir(p) && !isFile(p)) { if (o.force) return; throw fsError('ENOENT', 'rm', p, 'no such file or directory'); }
        if (e.isRoot(p) || !e.writable(p)) throw fsError('EACCES', 'rm', p, 'permission denied');
        if (isDir(p) && !o.recursive) throw fsError('EISDIR', 'rm', p, 'is a directory');
        e.removeTree(p);
      },
      cp: async (s, d, o = {}) => {
        s = norm(s); d = norm(d); if (!isDir(s) && !isFile(s)) throw fsError('ENOENT', 'cp', s, 'no such file or directory');
        if (isDir(s) && !o.recursive) throw fsError('EISDIR', 'cp', s, 'is a directory');
        writeCheck(d, 'cp'); e.copyTree(s, d);
      },
      mv: async (s, d) => {
        s = norm(s); d = norm(d); if (!isDir(s) && !isFile(s)) throw fsError('ENOENT', 'rename', s, 'no such file or directory');
        if (e.isRoot(s) || !e.writable(s)) throw fsError('EACCES', 'rename', s, 'permission denied');
        writeCheck(d, 'rename'); e.copyTree(s, d); e.removeTree(s);
      },
      chmod: async (p, mode) => { p = norm(p); if (!isDir(p) && !isFile(p)) throw fsError('ENOENT', 'chmod', p, 'no such file or directory'); if (!e.writable(p)) throw fsError('EPERM', 'chmod', p, 'operation not permitted'); (e.meta[p] = e.meta[p] || {}).mode = mode & 0o777; },
      resolvePath: (base, p) => norm(String(p).startsWith('/') ? p : base + '/' + p),
      getAllPaths: () => [...e.dirs, ...Object.keys(e.files)],
      realpath: async p => { p = norm(p); if (p !== '/dev/null' && !isDir(p) && !isFile(p)) throw fsError('ENOENT', 'realpath', p, 'no such file or directory'); return p; },
      symlink: async () => { throw Error('ln -s: 연습에서는 지원하지 않습니다'); }, link: async () => { throw Error('ln: 연습에서는 지원하지 않습니다'); },
      readlink: async p => { throw fsError('EINVAL', 'readlink', p, 'invalid argument'); }, utimes: async p => { p = norm(p); e.mtimes[p] = ++e.clock; }
    };
    return fs;
  }

  /* ── 엔진 ── */
  class Engine {
    constructor(data = {}, config = {}) {
      this.data = data; this.config = config;
      this.e = { user: USER, home: HOME, scratch: SCRATCH, login_host: HOST, node: LOGIN, port: 22 };
      this.events = new H.Events(); this.J = null; this.jbPromise = null; this.loader = config.loader || null;
      // 0.15.0: 진짜 실행기(H.LiveRun 등 run(req, files, roots, dirs) → {promise, cancel}). 없으면(Node 시험·설정 꺼짐) python3는 흉내, Rscript는 안내.
      this.live = config.runtime || null; this.liveCurrent = null; this.onRuntime = config.onRuntime || null;
      this.shells = []; this.defaultShell = null; this.activeShell = null;
      this.reset(config.start || 'sandbox');
    }
    get connection() { return this.activeShell ? this.activeShell.connection : 'connected'; }
    get cwd() { return this.activeShell.cwd; }
    get editor() { return this.activeShell?.editor || null; }
    set editor(v) { if (this.activeShell) this.activeShell.editor = v; }
    get jobs() { return this.cluster.jobs; }
    /* 미션의 표준 시작 상태(또는 자유 실습). 파일·작업·프로세스를 처음으로 되돌리고 탭은 하나만 남긴다. */
    reset(id) {
      // 0.15.0: 미션을 옮기면 이전 미션의 기록(제출·aprun·진짜 실행)과 그림 주소를 버리고, 진행 중인 진짜 실행은 멈추고 결과를 받지 않는다(epoch).
      this.epoch = (this.epoch || 0) + 1; if (this.liveCurrent) { try { this.liveCurrent.cancel('reset'); } catch (_) {} this.liveCurrent = null; }
      for (const m of Object.values(this.meta || {})) if (m && m.url && /^blob:/.test(m.url)) { try { URL.revokeObjectURL(m.url); } catch (_) {} }
      this.liveLog = []; this.aprunLog = []; this.submits = [];
      this.mission = id; this.sandbox = id === 'sandbox';
      this.files = {}; this.meta = {}; this.mtimes = {}; this.clock = 0; this.flags = {}; this.log = []; this.edits = []; this.notes = [];
      this.dirs = new Set(['/', '/home', '/scratch', '/tmp', '/opt', '/opt/modulefiles', '/var', '/var/spool', '/var/spool/pbs', '/var/spool/pbs/aux', HOME, SCRATCH]);
      this.procs = []; this.nextPid = 2419; this.tabSeq = 0;
      const base = Date.UTC(2026, 10, 23, 0, 30, 0); this.virtual = 0;
      const order = (H.CLI_MISSIONS || []).findIndex(x => x.id === id);
      this.cluster = new H.Cluster({ clock: () => base + this.virtual * 1000, firstJobId: 128450 + (order > 0 ? order * 37 : 0) });
      this.cluster.fs = engineFs(this); this.cluster.runner = job => this.runJob(job);
      this.seed(id);
      const m = [...(H.CLI_MISSIONS || []), ...(H.STORY_MISSIONS || [])].find(x => x.id === id); this.pending = null; if (m && m.start) { const r = m.start(this); if (r && typeof r.then === 'function') this.pending = r; }
      for (const s of this.shells) { s.bash = null; }
      this.shells = []; this.defaultShell = this.createShell(); this.activeShell = this.defaultShell;
    }
    moveMission(id) { this.reset(id); }
    seed(id) {
      const put = (p, t, mode) => { this.put(p, t); if (mode) this.meta[norm(p)] = Object.assign(this.meta[norm(p)] || {}, { mode }); };
      const mk = p => { const parts = norm(p).split('/').filter(Boolean); let cur = ''; for (const x of parts) { cur += '/' + x; this.dirs.add(cur); } };
      mk(HOME + '/src'); mk(SCRATCH + '/results');
      put(HOME + '/.bashrc', BASHRC); put(HOME + '/src/job.pbs', JOB_BASIC); put(HOME + '/main.c', MAIN_C); put(HOME + '/prep.py', PREP_PY);
      put(HOME + '/run.sh', RUN_SH, 0o644); put(HOME + '/build.sh', BUILD_SH, 0o644);
      put(HOME + '/README.txt', '이 연습장은 브라우저 안의 모의 환경입니다. 파일은 이 탭의 메모리에만 있고 서버로 보내지 않습니다.\n작업 공간: /scratch/user01\n명령 목록: help\n');
      put(SCRATCH + '/sim.log', SIM_LOG); put(SCRATCH + '/input.dat', 'mesh=fine\nsteps=5\n');
      put(SCRATCH + '/results/case01.out', 'case01 energy=-152.331\n'); put(SCRATCH + '/results/case02.out', 'case02 energy=-151.902\n'); put(SCRATCH + '/results/summary.txt', 'case01 ok\ncase02 ok\n');
      // 3장(작업) 미션과 자유 실습: 교재 예제 폴더(case01)에 스크립트·실행 파일·입력을 미리 둔다.
      if (/^M3|^sandbox/.test(id)) {
        const c = SCRATCH + '/case01'; mk(c);
        put(c + '/job_basic.pbs', JOB_BASIC); put(c + '/job_omp.pbs', JOB_OMP); put(c + '/job_mpi.pbs', JOB_MPI); put(c + '/job_hybrid.pbs', JOB_HYBRID); put(c + '/job_array.pbs', JOB_ARRAY);
        for (const [n, t] of Object.entries(JOB_BROKEN)) put(c + '/' + n, t);
        // 미리 만든 실행 파일은 교재 스크립트(모듈 줄이 없는 것도) 그대로 돌도록 정적 링크로 둔다. build/my_sim만 openmpi 동적 링크(교재 3.5 오류 4 연습용).
        for (const n of Object.keys(PROGRAMS)) if (n !== 'long_sim') this.makeBinary(c + '/' + n, n, []); // long_sim 은 M3-3 시작 상태에서만 만든다
        mk(c + '/build'); this.makeBinary(c + '/build/my_sim', 'my_sim', ['openmpi']);
        for (let i = 1; i <= 5; i++) put(c + '/input_' + i + '.dat', 'case=' + i + '\nviscosity=0.0' + i + '\n');
      }
      // 0.16.0(D043): 모든 시작 상태에 공용 저장소(읽기 전용, 파일마다 10GB로 보임)와 개인 모듈 파일(~/modulefiles/superfarm).
      const IR = H.IRIS;
      if (IR) {
        for (const d of ['/data', '/data/shared', '/data/shared/datasets', SHARED]) { this.dirs.add(d); this.meta[d] = { owner: 'dataadmin', group: 'shared', mode: 0o555, date: 'Nov 10 09:00' }; }
        for (let k = 1; k <= 5; k++) { const f = SHARED + '/iris_part_0' + k + '.csv'; this.files[f] = IR.csv; this.mtimes[f] = 0; this.meta[f] = { mode: 0o444, bytes: HUGE, owner: 'dataadmin', group: 'shared', date: 'Nov 10 09:00', huge: true }; }
        mk(MODDIR); put(MODDIR + '/superfarm', IR.superfarm);
        // 코스 A 4장 미션·자유 실습: 교재 4장의 작업 폴더 ~/iris_lab(스크립트 글자 그대로)
        if (/^M4-|^sandbox/.test(id)) { mk(HOME + '/iris_lab'); for (const n of ['iris_analysis.py', 'iris_analysis.R', 'job_iris.pbs']) put(HOME + '/iris_lab/' + n, IR.files[n]); }
        // 코스 B(실전): 홈 템플릿(~/templates) — 작업 스크립트는 일부러 틀린 것(설계서 4단계)
        if (/^B\d/.test(id)) { mk(HOME + '/templates'); put(HOME + '/templates/iris_analysis.py', IR.files['iris_analysis.py']); put(HOME + '/templates/iris_analysis.R', IR.files['iris_analysis.R']); put(HOME + '/templates/job_iris.pbs', IR.files['job_iris.broken.pbs']); }
      }
    }
    makeBinary(path, program, needs) { this.put(path, binaryText(program, needs)); this.meta[norm(path)] = { kind: 'binary', program, needs, mode: 0o755, bytes: 18000 + (program.length * 1361) % 9000 }; }

    /* ── 저장소 ── */
    path(s = '.') { const sh = this.activeShell; s = String(s).replace(/^~(?=\/|$)/, HOME).replace(/\$HOME/g, HOME).replace(/\$USER/g, USER); return norm(s, sh ? sh.cwd : HOME); }
    writable(p) { return [HOME, SCRATCH, '/tmp'].some(r => p === r || p.startsWith(r + '/')); }
    isRoot(p) { return [HOME, SCRATCH, '/tmp', '/', '/home', '/scratch'].includes(p); } // 홈·작업 공간 자체는 지우거나 옮기지 못함
    parent(p) { return p.slice(0, p.lastIndexOf('/')) || '/'; }
    mode(p) { const m = this.meta[p]?.mode; if (m !== undefined) return m; return this.dirs.has(p) ? 0o755 : this.meta[p]?.kind === 'binary' ? 0o755 : 0o644; }
    size(p) { const m = this.meta[p]; return m?.bytes ?? bytes(this.files[p] ?? ''); }
    children(p) { const head = p === '/' ? '/' : p + '/'; return [...new Set([...this.dirs, ...Object.keys(this.files)].filter(x => x !== p && x.startsWith(head) && !x.slice(head.length).includes('/')).map(x => x.slice(head.length)))].sort(); }
    put(p, t, opt = {}) {
      p = this.path(p); t = String(t).slice(0, FILE_CHARS);
      if (!(p in this.files) && Object.keys(this.files).length >= MAX_FILES) throw Error('연습 파일은 ' + MAX_FILES + '개까지 만들 수 있습니다.');
      if (Object.entries(this.files).reduce((n, [q, v]) => n + (q === p ? 0 : v.length), t.length) > MAX_BYTES) throw Error('연습 파일 용량 상한에 도달했습니다.');
      const keep = opt.keepMode && this.meta[p]?.mode !== undefined ? this.meta[p].mode : undefined;
      this.files[p] = t; if (this.meta[p] && !opt.keepMeta) { delete this.meta[p]; } if (keep !== undefined) this.meta[p] = { mode: keep };
      this.mtimes[p] = ++this.clock;
    }
    read(p) { const path = this.path(p); if (this.dirs.has(path)) throw Error(p + ': Is a directory'); if (!(path in this.files)) throw Error(p + ': No such file or directory'); return this.files[path]; }
    exists(p) { const path = this.path(p); return this.dirs.has(path) || path in this.files; }
    copyTree(src, target) {
      if (this.dirs.has(src)) { for (const d of [...this.dirs].filter(d => d === src || d.startsWith(src + '/'))) this.dirs.add(target + d.slice(src.length)); }
      for (const p of Object.keys(this.files).filter(p => p === src || p.startsWith(src + '/'))) { const t = target + p.slice(src.length), meta = this.meta[p]; this.put(t, this.files[p]); if (meta) this.meta[t] = JSON.parse(JSON.stringify(meta)); }
    }
    removeTree(path) {
      for (const p of Object.keys(this.files)) if (p === path || p.startsWith(path + '/')) { delete this.files[p]; delete this.meta[p]; delete this.mtimes[p]; }
      for (const d of [...this.dirs]) if (d === path || d.startsWith(path + '/')) this.dirs.delete(d);
    }
    perms(p) { const m = this.mode(p), r = (b, c) => (m & b ? c : '-'); return (this.dirs.has(p) ? 'd' : '-') + r(0o400, 'r') + r(0o200, 'w') + r(0o100, 'x') + r(0o40, 'r') + r(0o20, 'w') + r(0o10, 'x') + r(0o4, 'r') + r(0o2, 'w') + r(0o1, 'x'); }
    timeLabel(tick) { const m = 9 * 60 + (tick || 0); return '2026-11-23 ' + String(Math.floor(m / 60) % 24).padStart(2, '0') + ':' + String(m % 60).padStart(2, '0'); }
    stat(p) {
      const path = this.path(p), dir = this.dirs.has(path); if (!dir && !(path in this.files)) throw Error(p + ': No such file or directory');
      const kind = this.meta[path]?.kind || 'text';
      return { name: path.split('/').pop() || '/', path, type: dir ? 'dir' : 'file', size: dir ? 4096 : this.size(path), mtime: this.timeLabel(this.mtimes[path]), perms: this.perms(path), kind, writable: this.writable(path) };
    }
    /* ── SFTP 칸 ── */
    sftpList(dir, { hidden = false } = {}) {
      const path = this.path(dir); if (!this.dirs.has(path)) throw Error(dir + ': No such file or directory');
      return this.children(path).filter(n => hidden || !n.startsWith('.')).map(n => this.stat(norm(n, path))).sort((a, b) => (a.type === b.type ? a.name.localeCompare(b.name) : a.type === 'dir' ? -1 : 1));
    }
    sftpMkdir(dir, name) { const path = this.path(dir + '/' + name); if (!/^[\w.\-가-힣]+$/.test(name)) throw Error('폴더 이름에는 글자·숫자·._-만 쓰세요.'); if (!this.writable(path)) throw Error('Permission denied'); if (this.exists(path)) throw Error(name + ': File exists'); this.dirs.add(path); this.mtimes[path] = ++this.clock; return path; }
    sftpDelete(p) { const path = this.path(p); if (this.isRoot(path) || !this.writable(path)) throw Error('Permission denied'); if (!this.exists(path)) throw Error(p + ': No such file or directory'); this.removeTree(path); this.flags.sftpRemoved = true; return path; }
    pcFiles() { return Object.keys(Engine.PC_FILES); }
    upload(dir, name) {
      const target = this.path(dir || this.cwd); if (!this.dirs.has(target) || !this.writable(target + '/x')) return '올릴 수 없는 폴더입니다: ' + target;
      const names = name ? [name] : ['input.dat'];
      for (const n of names) { if (!(n in Engine.PC_FILES)) return '내 PC 예제 목록에 없는 파일입니다.'; this.put(target + '/' + n, Engine.PC_FILES[n]); }
      this.flags.uploaded = true; return names.join(', ') + ' → ' + target + ' 올림 (예제)';
    }
    download(name) { const content = this.read(name); this.flags.downloaded = true; this.flags.downloadedPaths = (this.flags.downloadedPaths || []).concat(this.path(name)).slice(-20); return content; }
    /* ── 편집 창(nano·vi) ── */
    saveEditor(textValue) { const sh = this.activeShell; if (!sh.editor) return; this.writeEditor(textValue); sh.editor = null; sh.editorMode = null; }
    writeEditor(textValue) { const sh = this.activeShell; if (!sh.editor) return; this.put(sh.editor, textValue, { keepMode: true }); this.edits.push({ path: sh.editor, tool: sh.editorMode || 'nano', text: String(textValue) }); this.flags.edited = true; }
    closeEditor() { const sh = this.activeShell; sh.editor = null; sh.editorMode = null; }

    /* ── 탭(셸) ── */
    createShell() {
      const sh = { id: ++this.tabSeq, cwd: HOME, history: [], editor: null, editorMode: null, pager: false, connection: 'connected', modules: [], modPaths: [], env: this.baseEnv(LOGIN), host: LOGIN, job: null, stack: [], jobsTable: [], bash: null, last: 0, clearRequested: false, pid: 2300 + this.tabSeq, tty: 'pts/' + (this.tabSeq - 1), bashrcDone: false };
      for (const m of ['path', 'read', 'put']) sh[m] = (...a) => this.withShell(sh, () => this[m](...a));
      sh.promptText = () => this.prompt(sh);
      this.shells.push(sh); return sh;
    }
    withShell(shell, fn) { const prev = this.activeShell; this.activeShell = shell; try { return fn(); } finally { this.activeShell = prev; } }
    select(shell) { if (this.shells.includes(shell)) this.activeShell = shell; return this.activeShell; }
    closeShell(shell) { if (shell === this.defaultShell) return; this.shells = this.shells.filter(s => s !== shell); this.procs = this.procs.filter(p => p.shell !== shell); if (this.activeShell === shell) this.activeShell = this.defaultShell; }
    canOpenShell() { return this.shells.length < MAX_TABS; }
    /* 다시 접속: 같은 탭에 새 로그인 셸(파일은 그대로, 환경 변수·모듈은 처음으로). */
    reconnect(shell = this.activeShell) { Object.assign(shell, { cwd: HOME, editor: null, editorMode: null, connection: 'connected', modules: [], modPaths: [], env: this.baseEnv(LOGIN), host: LOGIN, job: null, stack: [], jobsTable: [], bash: null, bashrcDone: false }); this.procs = this.procs.filter(p => p.shell !== shell || p.nohup); }
    baseEnv(host) { return { HOME, USER, LOGNAME: USER, SHELL: '/bin/bash', HOSTNAME: host, LANG: 'en_US.UTF-8', PATH: '/opt/pbs/bin:/usr/local/bin:/usr/bin:/bin', SCRATCH, TERM: 'xterm-256color', PWD: HOME }; }
    prompt(sh = this.activeShell) { const d = sh.cwd === HOME ? '~' : sh.cwd === '/' ? '/' : sh.cwd.split('/').pop(); return '[' + USER + '@' + sh.host + ' ' + d + ']$ '; }
    welcome() { return 'Last login: Mon Nov 23 09:12:44 2026 from 10.20.30.41\n' + '*** 슈퍼컴퓨터 연습 환경(모의) — 로그인 노드 ' + LOGIN + ' ***\n' + '* 계산은 로그인 노드에서 직접 돌리지 말고 PBS 작업(qsub)으로 제출하세요.\n' + '* 작업 공간: /scratch/user01   명령 목록: help\n'; }

    /* ── just-bash 불러오기 ── */
    async ensureBash() {
      if (this.J) return this.J;
      if (!this.jbPromise) this.jbPromise = Promise.resolve().then(() => this.loader ? this.loader() : global.HPCTrainingJustBash).then(J => { if (!J || !J.Bash || !J.defineCommand) throw Error('just-bash 묶음이 없습니다'); this.J = J; return J; });
      return this.jbPromise;
    }
    // 0.15.0: 진짜 실행기가 있으면 한 줄 시간 제한을 10분으로(런타임 받기 최대 300초 + 실행 180초는 실행기가 따로 끊는다). 반복·명령 수 제한은 그대로.
    makeBash(ctx, env, cwd) { return new this.J.Bash({ fs: engineFs(this), cwd, env, customCommands: this.commands(ctx), executionLimits: this.live ? Object.assign({}, LIMITS, { maxExecutionTimeMs: 600000 }) : LIMITS }); }
    vnow() { return this.virtual; }
    /* date 가 답하는 시각: 작업 시계(09:30 + 가상 초)와 파일 시계(09:00 + 분) 가운데 늦은 쪽. UTC 칸에 한국 시각을 담는다. */
    nowDate() { return new Date(Math.max(Date.UTC(2026, 10, 23, 9, 30, 12) + this.virtual * 1000, Date.UTC(2026, 10, 23, 9, 0, 12) + (this.clock || 0) * 60000)); }
    /* 가상 시간 sec초. 작업(qsub)과 백그라운드 프로세스가 진행된다. */
    async advance(sec) { this.virtual += sec; await this.cluster.tick(); }

    /* ── 한 줄 실행 ── 반환: 화면에 쓸 글자(끝 줄바꿈 없음). 탭 상태(편집 창·화면 지우기·접속 종료)는 shell에 남긴다. */
    async run(line, shell = this.activeShell, internal = false) {
      const sh = shell; line = String(line).replace(/\r/g, '');
      if (!line.trim()) return '';
      if (!internal && line.replace(/'[^']*'|"[^"]*"/g, '').includes('→')) { if (sh.history[sh.history.length - 1] !== line) sh.history.push(line); sh.last = 2; return "(연습 안내) '→'는 명령 순서를 뜻하는 기호입니다. 화살표 앞뒤 명령을 한 줄씩 따로 입력해 주세요."; }
      let echoed = '';
      if (!internal && /(^|[\s;&|])!!/.test(line)) { const prev = sh.history[sh.history.length - 1]; if (!prev) { sh.last = 1; return 'bash: !!: event not found'; } line = line.replace(/!!/g, prev); echoed = line + '\n'; } // 0.16.6: 펼친 줄을 먼저 보여 주고 실행
      if (sh.history[sh.history.length - 1] !== line) sh.history.push(line); if (sh.history.length > 200) sh.history.shift();
      await this.ensureBash();
      if (this.pending && !internal) { const pnd = this.pending; try { await pnd; } catch (e) { /* 시작 준비 실패: 알림은 화면이 낸다 */ } finally { if (this.pending === pnd) this.pending = null; } } // 시작 준비(코스 B 앞 단계 다시 실행 등)가 끝날 때까지 기다린다
      if (!sh.bash) { sh.bash = this.makeBash(this.ctxOf(sh), sh.env, sh.cwd); if (!sh.bashrcDone) { sh.bashrcDone = true; await this.exec(sh, 'source ~/.bashrc 2>/dev/null', true); } }
      await this.cluster.tick();
      if (sh.job && sh.job.state === 'F') { const t = await this.leaveJob(sh, true); return t + '\n' + await this.run(line, sh, internal); }
      let out = echoed + this.doneNotices(sh);
      const entry = { line: line.trim(), cwd: sh.cwd, host: sh.host, shell: sh.id, at: this.virtual, exit: 0, inJob: !!sh.job };
      const guard = this.hugeGuard(sh, line);
      const t = guard !== null ? (sh.last = 1, guard) : await this.runLine(sh, line, entry);
      entry.exit = sh.last; entry.cwdAfter = sh.cwd; if (!entry.skip) { this.log.push(entry); if (this.log.length > 400) this.log.shift(); }
      await this.cluster.tick();
      out += t;
      return out.replace(/\n+$/, '');
    }
    ctxOf(sh) { return { sh, host: () => sh.host, modules: () => sh.modules, setModules: m => { sh.modules = m; }, job: () => sh.job, batch: false, pe: null, vt: 0, apps: [] }; }
    async exec(sh, line, quiet) {
      const r = await sh.bash.exec(line, { env: Object.assign({}, sh.env, { PWD: sh.cwd, HOSTNAME: sh.host, LOADEDMODULES: sh.modules.join(':') }), cwd: sh.cwd, replaceEnv: true });
      if (r.env) { const keep = {}; let n = 0; for (const k of Object.keys(r.env)) if (/^[A-Za-z_][A-Za-z0-9_]*$/.test(k) && n++ < 300) keep[k] = String(r.env[k]); delete keep.LOADEDMODULES; sh.env = keep; if (keep.PWD && keep.PWD[0] === '/' && this.dirs.has(norm(keep.PWD))) sh.cwd = norm(keep.PWD); }
      return quiet ? { stdout: '', stderr: '', exitCode: r.exitCode } : r;
    }
    async runLine(sh, line, entry) {
      const trimmed = line.trim(), words = trimmed.split(/\s+/), first = words[0];
      const alone = !/[|;&<>`$()]/.test(trimmed);
      if (trimmed === 'help') return this.help();
      // 0.16.7: hint·힌트 — 지금 미션의 아직 안 된 첫 단계 힌트(-a 는 전체). 파일·가상 시간·작업·판정 기록을 건드리지 않는다. 대화형 작업 셸에서도 같다.
      if ((first === 'hint' || first === '힌트') && alone) { entry.skip = true; sh.last = 0; const rest = words.slice(1); if (rest.some(w => w !== '-a' && w !== '--all')) return '쓰는 법: hint (지금 단계의 힌트)  ·  hint -a (이 미션의 모든 단계)'; return this.hintText(rest.length > 0); }
      if (alone) {
        const args = words.slice(1).map(w => w.replace(/^(['"])(.*)\1$/, '$2'));
        if (first === 'exit' || first === 'logout') { sh.last = 0; if (sh.job) return this.leaveJob(sh, false); sh.connection = 'closed'; this.flags.exited = true; return 'logout\nConnection to ' + HOST + ' closed.'; }
        if (/^(nano|vi|vim)$/.test(first)) return this.openEditor(sh, first, args);
        if (first === 'qsub' && args.includes('-I')) return this.interactiveJob(sh, args);
        if (first === 'fg' || first === 'bg') return this.fgbg(sh, first, args);
        if (first === 'jobs') return this.jobsCmd(sh, args);
        if (first === 'sim-wait') return this.simWait(sh, args);
      }
      const bg = this.background(trimmed);
      if (bg) return this.startBackground(sh, bg, entry);
      let text = '';
      for (const { op, text: seg } of splitList(line)) {
        if ((op === '&&' && sh.last !== 0) || (op === '||' && sh.last === 0)) continue; // 0.16.6: && · || 도 하나씩 실행(앞 결과에 따라 건너뜀)
        if (/^\s*(?:sudo\s+)?rm\s+(?:-\S+\s+)*\/\*?\s*$/.test(seg) && /\s-\S*[rR]/.test(seg)) { sh.last = 1; text = joinOut(text, "rm: it is dangerous to operate recursively on '/'\nrm: use --no-preserve-root to override this failsafe\n" + hint('/ 는 지우지 않습니다(실제 서버도 막습니다). 지울 폴더를 정확히 적습니다.')); continue; }
        let r;
        // 0.16.6: 앞 줄의 종료 코드($?)를 다음 줄로 이어 준다(줄마다 따로 실행하므로).
        try { r = await this.exec(sh, (sh.last && /\$\?/.test(seg) ? '(exit ' + sh.last + ')\n' : '') + lsPipe(seg)); }
        catch (e) { sh.last = 1; return joinOut(text, '(연습 안내) 실행하지 못했습니다: ' + (e && e.message || e)); }
        sh.last = r.exitCode;
        const outText = String(r.stdout || '').replace(MARK, ''); let err = korean(String(r.stderr || '').replace(MARK, ''));
        if (r.exitCode && PY_LINE.test(seg)) err = joinOut(err, hint('파이썬·R 문장은 셸 프롬프트에 바로 칠 수 없습니다(대화형 실행은 이 연습장에 없습니다). nano 로 파일에 적은 뒤 python3 파일.py, Rscript 파일.R 로 실행합니다.'));
        text = joinOut(text, joinOut(outText, err));
        if (sh.connection === 'closed') break;
      }
      return text;
    }
    hintText(all) {
      const m = [...(H.CLI_MISSIONS || []), ...(H.STORY_MISSIONS || [])].find(x => x.id === this.mission);
      if (this.sandbox || !m || !Array.isArray(m.steps)) return '자유 실습 모드에는 정해진 미션 힌트가 없습니다. 명령어 목록은 help, 예제 명령은 왼쪽 「자유 실습 도구」를 참고하세요.';
      const name = String(m.id) + ' ' + m.title, done = m.steps.map(s => this.check(m, s.id)), n = m.steps.length, tip = s => s.hint || '(이 단계의 힌트가 아직 없습니다. 화면의 「힌트 보기」를 참고하세요.)';
      // 0.16.8: 더는 통과할 수 없는 단계(step.dead)가 있으면 같은 힌트를 되풀이하지 않고 초기화를 안내한다.
      const deadStep = m.steps.find((s, k) => !done[k] && typeof s.dead === 'function' && (() => { try { return !!s.dead(this); } catch (_) { return false; } })());
      const deadText = deadStep ? '(연습 안내) ' + (deadStep.deadText || '이 미션은 지금 상태로는 끝낼 수 없습니다. 왼쪽 목록에서 미션을 다시 선택하면 초기화됩니다.') : '';
      // 0.16.9: 아직 안 된 첫 단계가 왜 막혔는지(step.why) 한 줄.
      const first = done.indexOf(false), why = (() => { if (first < 0 || deadText) return ''; const s = m.steps[first]; try { return typeof s.why === 'function' ? String(s.why(this) || '') : ''; } catch (_) { return ''; } })();
      if (all) return ['[힌트] ' + name + ' — 전체 ' + n + '단계'].concat(m.steps.map((s, i) => '  ' + (i + 1) + '. ' + (done[i] ? '[완료] ' : '[ ] ') + s.label + '\n       ' + tip(s) + (why && i === first ? '\n       막힌 곳: ' + why : ''))).concat(deadText ? [deadText] : []).join('\n');
      if (deadText) return deadText;
      const i = done.indexOf(false);
      if (i < 0) return (H.STORY_MISSIONS || []).includes(m) ? '현재 단계의 모든 항목을 완료했습니다. 다음 단계로 이동해 보세요.' : '현재 미션의 모든 단계를 완료했습니다. 다음 미션으로 이동해 보세요.';
      return '[힌트] ' + name + ' — ' + (i + 1) + '/' + n + ' 단계\n  할 일: ' + m.steps[i].label + (why ? '\n  막힌 곳: ' + why : '') + '\n  해 보기: ' + tip(m.steps[i]) + '\n  (전체 단계는 hint -a)';
    }
    help() {
      return ['이 연습장에서 쓸 수 있는 명령 (사용 교육 2·3·4장)',
        '  탐색·파일   pwd cd ls(-l -a -h) mkdir(-p) cp(-r) mv rm(-r) touch cat head tail(-n) less grep(-n) find wc sort',
        '  권한·압축   chmod(+x, 755) tar(-czvf / -xzvf / -tzvf)',
        '  편집·셸     nano 파일, vi 파일, > >> 2>&1 |, echo, export, source ~/.bashrc, env',
        '  프로세스    ps(-u user01 -f), top, free -h, 명령 &, jobs, fg %1, bg %1, nohup, kill(-9) PID, pkill -u user01 이름',
        '  HPC 환경    module avail | list | load | unload | swap | purge,  gcc / mpicc 소스 -o 실행파일',
        '  작업(PBS)   qsub 스크립트, qsub -I -q debug -l select=1:ncpus=64, qstat(-u user01 -f -x -t -q), qdel 작업번호',
        '  실행(ALPS)  aprun -n -N -d -S -j -cc (작업 안에서만), apstat(-u user01), apkill Apid',
        '  Python·R    module use ~/modulefiles → module load superfarm → which python3 Rscript, python3 파일.py, Rscript 파일.R  (브라우저 안에서 실제 실행)',
        '  공용 자료   /data/shared/datasets/iris_large/ (읽기 전용, 파일마다 10GB — cat·cp 대신 head·직접 읽기)',
        '  연습 도구   sim-wait [분]  가상 시간을 보내 작업·백그라운드 프로세스를 진행시킵니다.',
        '              hint [-a]      지금 미션에서 아직 안 된 단계의 힌트를 봅니다(-a 는 모든 단계).',
        '파일 주고받기(scp·rsync)는 왼쪽 SFTP 칸에서 합니다. 이 연습장은 이미 로그인 노드에 접속한 상태입니다.'].join('\n');
    }

    /* ── 편집 창 ── */
    openEditor(sh, cmd, args) {
      const name = args.filter(a => a[0] !== '-')[0];
      if (!name) { sh.last = 1; return '(연습 안내) 파일 이름을 함께 쓰세요: ' + cmd + ' 파일이름'; }
      const path = this.withShell(sh, () => this.path(name));
      if (this.dirs.has(path)) { sh.last = 1; return cmd + ': ' + name + ': Is a directory'; }
      if (!(path in this.files)) { if (!this.dirs.has(this.parent(path))) { sh.last = 1; return cmd + ': ' + name + ': No such file or directory'; } if (!this.writable(path)) { sh.last = 1; return cmd + ': ' + name + ': Permission denied'; } }
      if (this.meta[path]?.kind === 'binary' || this.meta[path]?.kind === 'archive' || this.meta[path]?.kind === 'png' || this.meta[path]?.kind === 'data') { sh.last = 1; return '(연습 안내) ' + name + '은(는) 글자 파일이 아니라 편집하지 않습니다.'; }
      sh.editor = path; sh.editorMode = cmd === 'nano' ? 'nano' : 'vi'; sh.last = 0; this.flags['open:' + sh.editorMode] = true; return '';
    }

    /* ── 백그라운드 프로세스(&·jobs·fg·bg·kill) ── */
    background(line) {
      const bare = line.replace(/'[^']*'|"(?:\\.|[^"\\])*"/g, '""');
      if (!/[^&]&\s*$/.test(bare) || /&&\s*$/.test(bare) || /[;|]/.test(bare.replace(/2>&1/g, '').replace(/&>/g, ''))) return null;
      let cmd = line.replace(/&\s*$/, '').trim(), nohup = false;
      if (/^nohup\s+/.test(cmd)) { nohup = true; cmd = cmd.replace(/^nohup\s+/, ''); }
      return { cmd, nohup, shown: line.trim() };
    }
    procSeconds(cmd) {
      if (/\bpython3?\s+\S*prep\.py/.test(cmd)) return 180;
      const m = /\bsleep\s+(\d+)/.exec(cmd); if (m) return Number(m[1]);
      return 600;
    }
    async startBackground(sh, bg, entry) {
      const pid = this.nextPid++, n = (sh.jobsTable.reduce((a, j) => Math.max(a, j.n), 0)) + 1;
      // 출력 파일(> prep.log 2>&1)은 실제처럼 바로 생긴다. 출력이 길게 걸리는 부분은 가상 시간으로 흘린다.
      let r; const redirected = /(^|\s)(>|>>|&>)/.test(bg.cmd);
      this.inBackground = true; // sleep 의 「바로 끝냅니다」 안내를 내지 않는다(백그라운드 프로세스는 가상 시간만큼 프로세스 표에 남는다)
      try { r = await this.exec(sh, (bg.nohup && !redirected ? bg.cmd + ' >> nohup.out 2>&1' : bg.cmd)); } catch (e) { r = { stdout: '', stderr: String(e && e.message || e), exitCode: 1 }; } finally { this.inBackground = false; }
      const name = bg.cmd.replace(/\s*(?:2>&1|&>\S+|>>?\s*\S+)/g, '').trim();
      const p = { pid, ppid: sh.pid, user: USER, cmd: name.replace(/^\.\//, ''), full: bg.cmd + ' &', start: this.virtual, end: this.virtual + (r.exitCode === 127 ? 0 : this.procSeconds(bg.cmd)), state: 'R', shell: sh, n, nohup: bg.nohup, exit: r.exitCode };
      this.procs.push(p); sh.jobsTable.push(p); sh.last = 0; entry.bgPid = pid;
      let out = '[' + n + '] ' + pid;
      if (bg.nohup && !redirected) out += '\nnohup: ignoring input and appending output to \'nohup.out\'';
      const so = String(r.stdout || '').replace(MARK, ''), se = korean(String(r.stderr || '').replace(MARK, ''));
      if (so) out += '\n' + so.replace(/\n$/, ''); if (se) out += '\n' + se.replace(/\n$/, '');
      return out;
    }
    jobState(p) { return p.state === 'T' ? 'Stopped' : this.virtual >= p.end ? (p.exit ? 'Exit ' + p.exit : 'Done') : 'Running'; }
    doneNotices(sh) {
      const done = sh.jobsTable.filter(p => p.state !== 'T' && (this.virtual >= p.end || p.state === 'killed'));
      if (!done.length) return '';
      const last = sh.jobsTable[sh.jobsTable.length - 1];
      const lines = done.map(p => '[' + p.n + ']' + (p === last ? '+' : '-') + '  ' + (p.state === 'killed' ? p.signal : this.jobState(p)).padEnd(24) + p.full.replace(/ &$/, ''));
      sh.jobsTable = sh.jobsTable.filter(p => !done.includes(p)); this.procs = this.procs.filter(p => !done.includes(p));
      return lines.join('\n') + '\n';
    }
    jobsCmd(sh) { sh.last = 0; this.flags.jobsRan = true; const last = sh.jobsTable[sh.jobsTable.length - 1]; return sh.jobsTable.map(p => '[' + p.n + ']' + (p === last ? '+' : '-') + '  ' + this.jobState(p).padEnd(24) + p.full).join('\n'); }
    pickJob(sh, spec) { if (!sh.jobsTable.length) return null; if (!spec) return sh.jobsTable[sh.jobsTable.length - 1]; const m = /^%?(\d+)$/.exec(spec); return m ? sh.jobsTable.find(p => p.n === Number(m[1])) || null : sh.jobsTable.find(p => p.cmd.startsWith(spec.replace(/^%/, ''))) || null; }
    async fgbg(sh, cmd, args) {
      const p = this.pickJob(sh, args[0]);
      if (!p) { sh.last = 1; return 'bash: ' + cmd + ': ' + (args[0] || 'current') + ': no such job'; }
      if (cmd === 'bg') { if (p.state !== 'T') { sh.last = 1; return 'bash: bg: job ' + p.n + ' already in background'; } p.state = 'R'; p.end = this.virtual + Math.max(1, p.remain || 60); sh.last = 0; return '[' + p.n + ']+ ' + p.full; }
      // fg: 전면으로 가져와 끝날 때까지 기다린다(모의: 남은 가상 시간을 바로 보냄).
      if (p.state === 'T') { p.state = 'R'; p.end = this.virtual + Math.max(1, p.remain || 60); }
      const wait = Math.max(0, p.end - this.virtual); await this.advance(wait);
      sh.jobsTable = sh.jobsTable.filter(x => x !== p); this.procs = this.procs.filter(x => x !== p); sh.last = p.exit || 0; this.flags.fgRan = true;
      return p.full.replace(/ &$/, '') + (wait ? '\n(연습 안내) 끝날 때까지 기다렸습니다(가상 시간 ' + Math.round(wait / 60) + '분).' : '');
    }
    signal(p, sig) {
      if (sig === 'STOP' || sig === 'TSTP') { p.state = 'T'; p.remain = Math.max(1, p.end - this.virtual); return; }
      if (sig === 'CONT') { if (p.state === 'T') { p.state = 'R'; p.end = this.virtual + (p.remain || 60); } return; }
      p.state = 'killed'; p.signal = sig === 'KILL' ? 'Killed' : 'Terminated'; p.end = this.virtual; this.flags.killed = true; this.flags['killed:' + p.cmd] = true;
    }
    async simWait(sh, args) { const min = Math.min(600, Math.max(1, Number(args[0]) || 1)); await this.advance(min * 60); sh.last = 0; this.flags.waited = true; return '(연습) 가상 시간 ' + min + '분이 지났습니다.'; }

    /* ── 대화형 작업(qsub -I) ── */
    async interactiveJob(sh, args) {
      const cl = this.cluster;
      if (sh.job) { sh.last = 1; return 'qsub: 이미 작업 안에 있습니다. exit 로 나간 뒤 다시 실행하세요.'; }
      const r = cl.submit({ user: USER, home: HOME, workdir: sh.cwd, scriptName: '', scriptText: '', argv: args.slice(), env: sh.env, host: sh.host });
      if (r.error) { sh.last = 1; return r.error; }
      const job = r.job, id = cl.jobId(job); let out = 'qsub: waiting for job ' + id + ' to start\n';
      for (let i = 0; i < 30 && job.state === 'Q'; i++) await this.advance(1);
      if (job.state !== 'R') { await cl.del(String(job.seq), USER); sh.last = 1; return out + 'qsub: job ' + id + ' deleted (자원이 비지 않아 기다리기를 멈췄습니다)'; }
      out += 'qsub: job ' + id + ' ready\n';
      sh.stack.push({ host: sh.host, cwd: sh.cwd, env: sh.env, modules: sh.modules.slice() });
      sh.job = job; job.liveApps = []; sh.host = cl.mom; sh.modules = sh.modules.slice();
      sh.env = Object.assign({}, sh.env, { HOSTNAME: cl.mom, PBS_O_WORKDIR: job.workdir, PBS_JOBID: id, PBS_JOBNAME: job.name, PBS_QUEUE: job.queue, PBS_ENVIRONMENT: 'PBS_INTERACTIVE', NCPUS: String(job.ncpus) });
      sh.bash = this.makeBash(this.ctxOf(sh), sh.env, sh.cwd); this.flags.interactive = true; sh.last = 0;
      return out + hint('대화형 작업이 시작됐습니다. 지금 셸은 서비스 노드(' + cl.mom + ')에 있고, 계산 노드에서 돌리려면 aprun 을 씁니다. 끝내려면 exit.');
    }
    async leaveJob(sh, killed) {
      const job = sh.job, s = sh.stack.pop(), cl = this.cluster; let out = '';
      if (!killed) { out += 'logout\n'; await cl.endInteractive(job); } else out += '=>> PBS: job killed: walltime ' + job.walltime + ' exceeded limit ' + job.walltime + '\n';
      out += '\nqsub: job ' + cl.jobId(job) + ' completed';
      sh.job = null; if (s) { sh.host = s.host; sh.cwd = s.cwd; sh.env = s.env; sh.modules = s.modules; }
      sh.bash = this.makeBash(this.ctxOf(sh), sh.env, sh.cwd); this.flags.leftInteractive = true;
      return out;
    }

    /* ── 배치 작업 실행(가상 시간으로 한 번에) ── */
    async runJob(job) {
      const cl = this.cluster, id = cl.jobId(job), nodefile = '/var/spool/pbs/aux/' + id;
      const sh = { id: 0, cwd: job.home, host: cl.mom, modules: [], modPaths: [], env: null, job, history: [], jobsTable: [], stack: [] };
      const ctx = { sh, host: () => sh.host, modules: () => sh.modules, setModules: m => { sh.modules = m; }, job: () => job, batch: true, vt: 0, limit: job.walltime, apps: [], abort: new AbortController(), killed: false, pe: null };
      const env = Object.assign(job.exportAll ? Object.assign({}, job.env) : {}, this.baseEnv(cl.mom), {
        PBS_O_WORKDIR: job.workdir, PBS_O_HOME: job.home, PBS_O_HOST: job.host, PBS_O_QUEUE: job.queue, PBS_O_LOGNAME: job.user, PBS_JOBID: id, PBS_JOBNAME: job.name, PBS_QUEUE: job.queue,
        PBS_NODEFILE: nodefile, PBS_ENVIRONMENT: 'PBS_BATCH', NCPUS: String(job.ncpus), TMPDIR: '/tmp', PWD: job.home
      });
      if (job.parent) env.PBS_ARRAY_INDEX = String(job.index), env.PBS_ARRAY_ID = cl.jobId(job.parent);
      if (job.ompthreads) env.OMP_NUM_THREADS = String(job.ompthreads);
      String(job.vars || '').split(',').forEach(kv => { const i = kv.indexOf('='); if (i > 0) env[kv.slice(0, i)] = kv.slice(i + 1); });
      sh.env = env;
      this.files[nodefile] = job.nodes.map(n => (n + '\n').repeat(job.mpiprocs)).join('');
      const bash = this.makeBash(ctx, env, job.home);
      const TIMED = ['sleep', 'aprun', 'python3', 'python', 'Rscript'];
      const pre = '__hpc_w() { command "$@"; __hpc_rc=$?; __hpc_killed && exit 271; return $__hpc_rc; }; ' + TIMED.map(n => n + '() { __hpc_w ' + n + ' "$@"; }').join('; ');
      let body = job.script.replace(/\r/g, ''); const nl = body.indexOf('\n');
      body = /^#!/.test(body) ? pre + (nl < 0 ? '' : body.slice(nl)) : pre + '; ' + body;
      body = lsPipe(body);
      const r = await bash.exec(body, { env, cwd: job.home, replaceEnv: true, signal: ctx.abort.signal });
      const chunks = []; let t = 0, last = 0, m; const outAll = r.stdout || ''; MARK.lastIndex = 0;
      while ((m = MARK.exec(outAll))) { if (m.index > last) chunks.push({ t, s: outAll.slice(last, m.index) }); t += Number(m[1]); last = m.index + m[0].length; }
      if (last < outAll.length) chunks.push({ t, s: outAll.slice(last) });
      let err = korean(String(r.stderr || '').replace(MARK, ''));
      if (ctx.killed) err = err.replace(/bash: execution aborted\n?$/, '');
      const code = ctx.oom ? 137 : r.exitCode;
      return { chunks, err, exit: code, vtime: Math.max(ctx.vt, t), killed: ctx.killed, apps: ctx.apps };
    }

    /* ── 교재 명령(just-bash 사용자 명령) ── */
    commands(ctx) {
      const J = this.J, self = this, cl = this.cluster, list = [];
      const def = (names, fn) => names.split(' ').forEach(n => list.push(J.defineCommand(n, (args, c) => fn(args, c, n))));
      const nodeNow = () => ctx.pe ? ctx.pe.node : ctx.host();
      const hasMod = base => ctx.modules().some(m => m.split('/')[0] === base);
      const sleepFor = (sec) => { if (!(sec > 0)) return ''; if (ctx.batch) { if (ctx.killed) return ''; ctx.vt += sec; if (ctx.vt > ctx.limit) ctx.killed = true; return mark(sec); } return ''; };
      const notFound = (n, h) => fail('bash: ' + n + ': command not found\n' + (h ? hint(h) : ''), 127);

      def('hostname', () => ok(nodeNow() + '\n'));
      def('whoami logname', () => ok(USER + '\n'));
      def('id', () => ok('uid=5001(' + USER + ') gid=5001(' + USER + ') groups=5001(' + USER + '),6000(hpcusers)\n'));
      def('groups', () => ok(USER + ' hpcusers\n'));
      def('uname', a => ok(a.includes('-a') ? 'Linux ' + nodeNow() + ' 4.18.0-477.el8.x86_64 #1 SMP x86_64 GNU/Linux\n' : a.includes('-n') ? nodeNow() + '\n' : 'Linux\n'));
      def('nproc', () => ok((ctx.pe ? ctx.pe.depth : ctx.job() && ctx.batch ? 1 : 64) + '\n'));
      def('__hpc_killed', () => ({ stdout: '', stderr: '', exitCode: ctx.killed ? 0 : 1 }));
      def('sleep', async a => {
        if (!a.length) return fail("sleep: missing operand\n");
        let total = 0; for (const x of a) { const m = /^(\d+(?:\.\d+)?)([smh]?)$/.exec(x); if (!m) return fail("sleep: invalid time interval '" + x + "'\n"); total += Number(m[1]) * ({ '': 1, s: 1, m: 60, h: 3600 })[m[2]]; }
        if (!ctx.batch) { if (total > 5 && !self.inBackground) return ok(hint('sleep ' + a.join(' ') + ': 연습장에서는 기다리지 않고 바로 끝냅니다. 오래 걸리는 일은 & 로 백그라운드에 두거나 작업으로 제출합니다.')); return ok(''); }
        return ok(sleepFor(total));
      });
      // ls: just-bash의 ls는 권한을 늘 -rw-r--r--로 보여 준다. 교재의 ls -l·-lh·-la가 권한·크기를 바로 보여 주도록 직접 만든다.
      def('ls ll', async (a, c, n) => {
        let flags = n === 'll' ? 'l' : ''; const names = [];
        for (const x of a) { if (/^-[a-zA-Z1]+$/.test(x)) flags += x.slice(1); else if (x === '--') continue; else names.push(x); }
        const L = flags.includes('l'), one = flags.includes('1'), rec = flags.includes('R'), sep = one ? '\n' : '  ', all = flags.includes('a'), almost = flags.includes('A'), hum = flags.includes('h'), dirOnly = flags.includes('d'), rev = flags.includes('r'), byTime = flags.includes('t');
        const size = b => !hum ? String(b) : b >= 1073741824 ? (b / 1073741824).toFixed(b < 10737418240 ? 1 : 0).replace(/\.0$/, '') + 'G' : b < 1024 ? String(b) : b < 1048576 ? (b / 1024).toFixed(b < 10240 ? 1 : 0).replace(/\.0$/, '') + 'K' : (b / 1048576).toFixed(1).replace(/\.0$/, '') + 'M';
        const line = (p, shown) => { const st = self.stat(p), m = self.meta[p] || {}; return self.perms(p) + ' ' + (self.dirs.has(p) ? '2' : '1') + ' ' + (m.owner || USER) + ' ' + (m.group || USER) + ' ' + size(st.size).padStart(hum ? 5 : 6) + ' ' + (m.date || 'Nov 23 ' + st.mtime.slice(11)) + ' ' + shown; };
        const color = (p, s) => s;
        const listDir = p => { let names2 = self.children(p).filter(x => all || almost || !x.startsWith('.')); if (all) names2 = ['.', '..'].concat(names2); if (byTime) names2.sort((x, y) => (self.mtimes[norm(y, p)] || 0) - (self.mtimes[norm(x, p)] || 0)); if (rev) names2.reverse(); return names2; };
        let out = '', err = '', code = 0; const targets = names.length ? names : ['.'];
        const files = [], dirs = [];
        for (const t of targets) { const p = norm(t.replace(/^~(?=\/|$)/, HOME), c.cwd); if (!self.dirs.has(p) && !(p in self.files)) { err += "ls: cannot access '" + t + "': No such file or directory\n"; code = 2; continue; } if (self.dirs.has(p) && !dirOnly) dirs.push([t, p]); else files.push([t, p]); }
        if (files.length) out += L ? files.map(([t, p]) => line(p, t)).join('\n') + '\n' : files.map(([t]) => t).join(sep) + '\n';
        const showDir = ([t, p]) => {
          if (targets.length > 1 || rec) out += (out ? '\n' : '') + t + ':\n';
          const items = listDir(p);
          if (L) { const total = items.filter(x => x !== '.' && x !== '..').reduce((s, x) => s + Math.ceil(self.size(norm(x, p)) / 4096) * 4, 0); out += 'total ' + total + '\n' + items.map(x => line(x === '.' ? p : x === '..' ? self.parent(p) : norm(x, p), color(norm(x, p), x))).join('\n') + (items.length ? '\n' : ''); }
          else if (items.length) out += items.join(sep) + '\n';
          if (rec) items.filter(x => x !== '.' && x !== '..' && self.dirs.has(norm(x, p))).forEach(x => showDir([t.replace(/\/$/, '') + '/' + x, norm(x, p)])); // 0.16.6: -R 은 아래 폴더까지
        };
        dirs.forEach(showDir);
        if (L) self.flags.longList = true;
        return { stdout: out, stderr: err, exitCode: code };
      });
      def('less more', async (a, c) => { const r = await c.exec('cat ' + a.filter(x => x[0] !== '-').map(shq).join(' '), { cwd: c.cwd, stdin: a.length ? undefined : String(c.stdin || '') }); return { stdout: r.stdout, stderr: (r.stderr || '') + (String(r.stdout || '').split('\n').length > 40 ? hint('연습장의 less·more 는 쪽을 나누지 않고 한꺼번에 보여 줍니다(실제는 Space 로 넘기고 q 로 나갑니다).') : ''), exitCode: r.exitCode }; });
      // 0.16.6: history·clear 는 파이프·; 뒤에서도 되게 사용자 명령으로 둔다.
      def('history', a => { const all = ctx.sh.history.map((h, i) => String(i + 1).padStart(5) + '  ' + h), k = /^\d+$/.test(a[0] || '') ? Number(a[0]) : all.length; return ok(all.slice(Math.max(0, all.length - k)).join('\n') + (all.length ? '\n' : '')); });
      def('clear', () => { ctx.sh.clearRequested = true; return ok(''); });
      // 0.16.8: hint·힌트 를 명령으로도 둔다 — hint; echo $? 나 hint | cat 처럼 이어 써도 된다(혼자 친 hint 는 한 줄 실행 앞단에서 처리).
      def('hint 힌트', a => ok((a.some(w => w !== '-a' && w !== '--all') ? '쓰는 법: hint (지금 단계의 힌트)  ·  hint -a (이 미션의 모든 단계)' : self.hintText(a.length > 0)) + '\n'));
      // date: 파일 시각·작업 시각과 같은 연습용 가상 시계(2026-11-23 아침, KST)로 답한다. 전에는 실제 시계(UTC)였다.
      def('date', a => {
        const d = self.nowDate(), p2 = n => String(n).padStart(2, '0'), DAY = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'], MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
        const v = { Y: d.getUTCFullYear(), m: p2(d.getUTCMonth() + 1), d: p2(d.getUTCDate()), H: p2(d.getUTCHours()), M: p2(d.getUTCMinutes()), S: p2(d.getUTCSeconds()), a: DAY[d.getUTCDay()], b: MON[d.getUTCMonth()], Z: 'KST', z: '+0900', s: Math.floor(d.getTime() / 1000) - 32400, j: String(Math.floor((d - Date.UTC(d.getUTCFullYear(), 0, 0)) / 86400000)).padStart(3, '0'), n: '\n', '%': '%' };
        v.F = v.Y + '-' + v.m + '-' + v.d; v.T = v.H + ':' + v.M + ':' + v.S; v.R = v.H + ':' + v.M; v.e = String(d.getUTCDate()).padStart(2); v.y = String(v.Y).slice(2); v.D = v.m + '/' + v.d + '/' + v.y; v.h = v.b; v.c = v.a + ' ' + v.b + ' ' + v.e + ' ' + v.T + ' ' + v.Y;
        const other = a.filter(x => x[0] !== '+' && x !== '-u'); if (other.length) return fail("date: invalid option -- '" + other[0].replace(/^-+/, '') + "'\n" + hint('연습장의 date 는 date 와 date +형식(예: date +%F, date "+%Y-%m-%d %H:%M:%S")만 답합니다. 시각은 연습용 가상 시계입니다.'));
        const fmt = a.find(x => x[0] === '+');
        return ok((fmt ? fmt.slice(1).replace(/%([A-Za-z%])/g, (m, k) => k in v ? v[k] : m) : v.a + ' ' + v.b + ' ' + v.e + ' ' + v.T + ' KST ' + v.Y) + '\n');
      });
      // seq: 묶음 라이브러리의 seq 는 반복 한도(2000)에 걸린다. 10만 개까지 직접 낸다.
      def('seq', a => {
        const nums = a.map(Number); if (!a.length || a.length > 3 || a.some(x => !/^-?\d+(\.\d+)?$/.test(x))) return fail('seq: ' + (a.length ? "invalid argument" : 'missing operand') + '\n' + hint('연습장의 seq 는 seq 끝, seq 처음 끝, seq 처음 간격 끝 (숫자만) 꼴을 씁니다.'));
        const [s, st, e] = nums.length === 1 ? [1, 1, nums[0]] : nums.length === 2 ? [nums[0], 1, nums[1]] : nums; if (!st) return fail("seq: invalid Zero increment value: '0'\n");
        const n = Math.floor((e - s) / st + 1e-9) + 1; if (n > 100000) return fail(hint('seq 는 연습장에서 10만 개까지만 냅니다(연습 한도).'));
        const dec = Math.max(...a.slice(0, a.length === 3 ? 2 : 1).concat(a.length === 1 ? [] : [a[0]]).map(x => (x.split('.')[1] || '').length)); let out = ''; for (let k = 0; k < n; k++) out += (s + k * st).toFixed(dec) + '\n';
        return ok(out);
      });
      def('df', () => ({ stdout: 'Filesystem      Size  Used Avail Use% Mounted on\n/dev/sda2        50G   18G   33G  36% /\nlustre-home     2.0T  1.1T  900G  55% /home\nlustre-scratch  500T  312T  188T  63% /scratch\nlustre-shared   100T   71T   29T  71% /data/shared\n', stderr: hint('교육용 가상값입니다(실제 저장소 크기가 아닙니다).'), exitCode: 0 }));
      // 모듈(교재 2.5): avail·list·load·unload·swap·purge·show.
      def('module', a => {
        const sub = a[0], names = a.slice(1); let err = '', code = 0;
        const sh0 = ctx.sh || {}; if (!sh0.modPaths) sh0.modPaths = [];
        const personal = () => sh0.modPaths.includes(MODDIR) && (MODDIR + '/superfarm') in self.files ? ['superfarm'] : [];
        const find = q => [...MODULES, ...personal()].find(m => m === q || m.split('/')[0] === q && !q.includes('/')) || null;
        const load = q => { const full = find(q); if (!full) { err += "ERROR: Unable to locate a modulefile for '" + q + "'\n" + (q === 'superfarm' ? hint('superfarm은 개인 모듈 경로에 있습니다. 먼저 module use ~/modulefiles 를 실행합니다(교재 4.1).') : ''); code = 1; return; } const cur = ctx.modules(); if (cur.includes(full)) return; const base = full.split('/')[0]; const clash = cur.find(m => m.split('/')[0] === base || (COMPILER_FAMILY.includes(base) && COMPILER_FAMILY.includes(m.split('/')[0]))); if (clash) { err += "ERROR: Module '" + full + "' conflicts with the currently loaded module(s) '" + clash + "'\n" + hint('먼저 module unload ' + clash + ' 하거나 module swap ' + clash + ' ' + full + ' 을 씁니다.'); code = 1; return; } ctx.setModules(cur.concat(full)); };
        switch (sub) {
          case 'avail': case 'av': err = '------------------- /opt/modulefiles -------------------\n' + MODULES.join('   ') + '\n' + (personal().length ? '------------------- ' + MODDIR + ' -------------------\n' + personal().join('   ') + '\n' : '') + '(교육용 가상 모듈 목록 — 실제 설치 목록이 아님' + (personal().length ? '. superfarm은 이 브라우저 안 Python·R로 실제 실행됩니다' : '') + ')\n'; self.flags.moduleAvail = true; break;
          case 'use': { const dirs = names.filter(x => x[0] !== '-'); if (!dirs.length) { err = 'module: use: 디렉터리가 필요합니다\n'; code = 1; break; } for (const d0 of dirs) { const d = norm(String(d0).replace(/^~(?=\/|$)/, HOME), ctx.sh ? ctx.sh.cwd : HOME); if (!self.dirs.has(d)) { err += "ERROR: Directory '" + d0 + "' not found\n"; code = 1; continue; } if (!sh0.modPaths.includes(d)) sh0.modPaths.unshift(d); } if (!code) self.flags.moduleUse = true; break; }
          case 'unuse': names.forEach(d0 => { const d = norm(String(d0).replace(/^~(?=\/|$)/, HOME), ctx.sh ? ctx.sh.cwd : HOME); sh0.modPaths = sh0.modPaths.filter(x => x !== d); }); break;
          case 'list': case 'li': { const cur = ctx.modules(); err = cur.length ? 'Currently Loaded Modulefiles:\n ' + cur.map((m, i) => (i + 1) + ') ' + m).join('   ') + '\n' : 'No Modulefiles Currently Loaded.\n'; self.flags.moduleList = true; break; }
          case 'load': case 'add': if (!names.length) { err = 'module: load: 모듈 이름이 필요합니다\n'; code = 1; } names.forEach(load); break;
          case 'unload': case 'rm': names.forEach(q => ctx.setModules(ctx.modules().filter(m => q.includes('/') ? m !== q : m.split('/')[0] !== q))); break;
          case 'swap': case 'switch': {
            if (names.length !== 2) { err = 'usage: module swap <old> <new>\n'; code = 1; break; }
            const [o, nw] = names, cur = ctx.modules(), had = cur.find(m => m === o || m.split('/')[0] === o);
            if (!had) { err = "ERROR: Module '" + o + "' is not loaded\n"; code = 1; break; }
            if (!find(nw)) { err = "ERROR: Unable to locate a modulefile for '" + nw + "'\n"; code = 1; break; }
            ctx.setModules(cur.filter(m => m !== had)); load(nw); if (!code) self.flags.moduleSwap = true; break;
          }
          case 'purge': ctx.setModules([]); break;
          case 'show': case 'display': names.forEach(q => { const f = find(q); if (!f) { err += "ERROR: Unable to locate a modulefile for '" + q + "'\n"; code = 1; } else err += '-------------------------------------------------------------------\n/opt/modulefiles/' + f + ':\n\nmodule-whatis   ' + f + ' (교육용 가상 모듈)\nprepend-path    PATH /opt/' + f + '/bin\n-------------------------------------------------------------------\n'; }); break;
          default: err = 'Usage: module [ avail | list | load <module> | unload <module> | swap <old> <new> | purge | show <module> ]\n'; code = sub ? 1 : 0;
        }
        return { stdout: '', stderr: err, exitCode: code };
      });
      // 컴파일러(교재 2.5): 소스가 있으면 모의 실행 파일을 만든다. mpicc는 openmpi, icc는 intel 모듈이 있어야 한다.
      def('gcc cc mpicc icc mpif90 gfortran', async (a, c, n) => {
        const need = n === 'mpicc' || n === 'mpif90' || n === 'cc' ? 'openmpi' : n === 'icc' ? 'intel' : null; // cc: 교재 2.6 「mpicc / cc」 — MPI 컴파일 래퍼로 본다
        if (need && !hasMod(need)) return notFound(n, need === 'openmpi' ? n + '는 MPI 모듈을 불러와야 생깁니다: module load gcc/12.2.0 openmpi/4.1.5' : 'icc는 intel 모듈을 불러와야 생깁니다: module load intel/2023.1');
        let outName = 'a.out'; const srcs = [];
        for (let i = 0; i < a.length; i++) { if (a[i] === '-o') outName = a[++i] || 'a.out'; else if (/^-o./.test(a[i])) outName = a[i].slice(2); else if (a[i][0] !== '-') srcs.push(a[i]); }
        if (a.includes('--version')) return ok((n === 'icc' ? 'icc (ICC) 2023.1.0' : 'gcc (GCC) ' + (ctx.modules().find(m => m.startsWith('gcc/'))?.split('/')[1] || '8.5.0')) + ' (교육용 모의)\n');
        if (!srcs.length) return fail(n + ': fatal error: no input files\ncompilation terminated.\n');
        let usesMpi = false;
        for (const s of srcs) { const p = norm(s, c.cwd); if (!(p in self.files)) return fail(n + ': error: ' + s + ': No such file or directory\n' + n + ': fatal error: no input files\ncompilation terminated.\n'); if (/#include\s*<mpi\.h>/.test(self.files[p])) usesMpi = true; }
        if (usesMpi && !need) return fail(srcs[0] + ':2:10: fatal error: mpi.h: No such file or directory\n    2 | #include <mpi.h>\n      |          ^~~~~~~\ncompilation terminated.\n' + hint('MPI 프로그램은 mpicc로 컴파일합니다(module load openmpi/4.1.5 뒤).'));
        const outPath = norm(outName, c.cwd); if (!self.writable(outPath)) return fail('/usr/bin/ld: cannot open output file ' + outName + ': Permission denied\ncollect2: error: ld returned 1 exit status\n');
        const prog = PROGRAMS[outName.split('/').pop()] ? outName.split('/').pop() : 'user:' + srcs.map(s => norm(s, c.cwd)).join(',');
        self.makeBinary(outPath, prog, usesMpi ? ['openmpi'] : []); self.flags.compiled = true; self.flags['compiled:' + outName.split('/').pop()] = n;
        return ok('');
      });
      // 모의 실행 파일 본체(실행 파일의 내용이 부른다).
      def('__hpc_prog', async (a, c) => self.program(a[0], (a[1] || '-').split(',').filter(x => x && x !== '-'), a.slice(2), c, ctx, sleepFor));
      // python3(간이): print 문만 흉내 낸다. time.sleep은 가상 시간으로 센다.
      def('python python3', async (a, c, n) => {
        const real = hasMod('superfarm');
        if (!a.length) return fail(hint('대화형 Python은 이 연습장에서 열지 않습니다. python3 파일.py 로 실행합니다.'));
        if (a[0] === '--version' || a[0] === '-V') return ok('Python ' + (real ? RT_VERSION.python : '3.9.16') + '\n');
        if (real && self.live) return self.liveRun('python', a, c, ctx, sleepFor, n);
        if (real) return fail(hint('진짜 Python 실행이 이 사이트에서 꺼져 있어 실행하지 않습니다(관리자 설정). superfarm 없이 python3를 쓰면 print만 흉내 냅니다.'));
        if (a[0] === '-c') return self.fakePython(String(a[1] || ''), null, true);
        const p = norm(a[0], c.cwd); if (!(p in self.files)) return fail(n + ": can't open file '" + p + "': [Errno 2] No such file or directory\n", 2);
        const src = self.files[p];
        // 0.15.0: 시스템 python3(3.9 흉내)에는 분석 패키지가 없다 — 실제처럼 import에서 멈추고 모듈 안내.
        const pkg = /^\s*(?:import|from)\s+(pandas|numpy|matplotlib|sklearn|scipy|seaborn)\b/m.exec(src);
        if (pkg) { const ln = src.split('\n').findIndex(l => new RegExp('^\\s*(?:import|from)\\s+' + pkg[1] + '\\b').test(l)) + 1; return fail('Traceback (most recent call last):\n  File "' + p + '", line ' + ln + ', in <module>\nModuleNotFoundError: No module named \'' + pkg[1] + '\'\n' + hint('시스템 python3(3.9)에는 분석 패키지가 없습니다. module use ~/modulefiles → module load superfarm 뒤에 실행합니다(교재 4.1).'), 1); }
        let slept = 0; src.replace(/time\.sleep\((\d+(?:\.\d+)?)\)/g, (m, s) => { slept += Number(s) * ((/for\s+\w+\s+in\s+range\((\d+)\)/.exec(src) || [0, 1])[1] * 1); return m; });
        const fp = self.fakePython(src, a.slice(1), false, p); if (ctx.batch) fp.stdout += sleepFor(slept);
        return fp;
      });
      // 0.16.0(D043): R은 superfarm 모듈을 불러와야 생긴다(교재 4.1). Rscript 파일.R · Rscript -e '식'. 대화형 R은 열지 않는다.
      def('Rscript R', async (a, c, n) => {
        if (!hasMod('superfarm')) return notFound(n, 'R은 superfarm 모듈을 불러와야 생깁니다: module use ~/modulefiles → module load superfarm');
        if (a[0] === '--version') return ok((n === 'R' ? 'R' : 'Rscript (R)') + ' version ' + RT_VERSION.r + ' (교육용 모의 — 브라우저 안 webR)\n');
        if (n === 'R') return fail(hint('대화형 R은 이 연습장에서 열지 않습니다. Rscript 파일.R 로 실행합니다.'));
        if (!a.length) return fail('Usage: Rscript [options] file [args]\n   or: Rscript [options] -e expr [-e expr2 ...] [args]\n');
        if (!self.live) return fail(hint('진짜 R 실행이 이 사이트에서 꺼져 있어 실행하지 않습니다(관리자 설정).'));
        return self.liveRun('r', a, c, ctx, sleepFor, n);
      });
      // 0.16.0(D043): which — 교재 4.1 「which python3 Rscript」. superfarm을 불러오면 /opt/envs/superfarm/bin 의 것.
      def('which', a => {
        const names = a.filter(x => x[0] !== '-'); if (!names.length) return fail('', 1);
        const path = (ctx.sh && ctx.sh.env && ctx.sh.env.PATH) || '/opt/pbs/bin:/usr/local/bin:/usr/bin:/bin';
        const SYS = { qsub: '/opt/pbs/bin', qstat: '/opt/pbs/bin', qdel: '/opt/pbs/bin', pbsnodes: '/opt/pbs/bin', aprun: '/opt/cray/alps/default/bin', apstat: '/opt/cray/alps/default/bin', apkill: '/opt/cray/alps/default/bin' };
        let out = '', err = '', code = 0;
        for (const n of names) {
          let at = null;
          if (n === 'python3' || n === 'python') at = hasMod('superfarm') ? SF_BIN + '/' + n : n === 'python3' ? '/usr/bin/python3' : null;
          else if (n === 'Rscript' || n === 'R') at = hasMod('superfarm') ? SF_BIN + '/' + n : null;
          else if (n === 'mpicc' || n === 'mpif90') at = hasMod('openmpi') ? '/opt/openmpi/4.1.5/bin/' + n : null;
          else if (n === 'icc') at = hasMod('intel') ? '/opt/intel/2023.1/bin/icc' : null;
          else if (SYS[n]) at = SYS[n] + '/' + n;
          else if (Engine.COMMANDS.includes(n) || ['ls', 'cat', 'grep', 'bash', 'tar', 'head', 'tail', 'which'].includes(n)) at = '/usr/bin/' + n;
          if (at) out += at + '\n'; else { err += 'which: no ' + n + ' in (' + (hasMod('superfarm') ? SF_BIN + ':' : '') + path + ')\n'; code = 1; }
        }
        self.flags.which = (self.flags.which || []).concat({ names, out, superfarm: hasMod('superfarm') }).slice(-20);
        return { stdout: out, stderr: err, exitCode: code };
      });
      def('tar', async (a, c) => self.tar(a, c));
      def('ps', a => ok(self.ps(a, ctx)));
      def('top htop', (a, c, n) => ok(self.top(a, n)));
      def('free', a => { const g = a.includes('-g'), h = a.includes('-h'); const v = h ? ['251Gi', '38Gi', '196Gi', '2.1Gi', '17Gi', '211Gi', '4.0Gi', '0B', '4.0Gi'] : g ? ['251', '38', '196', '2', '17', '211', '4', '0', '4'] : ['263453696', '39845888', '205520896', '2201600', '18087000', '221250048', '4194300', '0', '4194300']; return ok('               total        used        free      shared  buff/cache   available\nMem:' + v.slice(0, 6).map(x => x.padStart(14)).join('').slice(2) + '\nSwap:' + v.slice(6).map(x => x.padStart(14)).join('').slice(3) + '\n'); });
      def('kill', a => self.kill(a, ctx));
      def('pkill', a => self.pkill(a, ctx));
      def('nohup', async (a, c) => { if (!a.length) return fail('nohup: missing operand\n'); const r = await c.exec(a.map(shq).join(' '), { cwd: c.cwd }); return { stdout: r.stdout, stderr: 'nohup: ignoring input\n' + (r.stderr || ''), exitCode: r.exitCode }; });
      def('jobs', () => ok(''));
      def('fg bg', (a, c, n) => fail('bash: ' + n + ': current: no such job\n'));
      def('ssh scp sftp rsync', (a, c, n) => fail(hint(n === 'ssh' ? '이 연습장은 이미 로그인 노드(' + LOGIN + ')에 접속한 상태입니다. 실제로는 PC의 SSH 접속 프로그램에서 ssh ' + USER + '@' + HOST + ' 로 접속합니다.' : '파일 주고받기(' + n + ')는 PC에서 실행하는 명령입니다. 이 연습장에서는 왼쪽 SFTP 칸으로 올리고 내려받으세요.')));
      def('sudo su', (a, c, n) => fail(n === 'sudo' ? USER + ' is not in the sudoers file.  This incident will be reported.\n' : 'su: Authentication failure\n'));
      def('wget curl git pip pip3 conda apt yum dnf', (a, c, n) => fail(hint(n + ': 이 연습장에서는 외부 연결과 프로그램 설치를 할 수 없습니다.')));
      def('sbatch squeue scancel srun sinfo', (a, c, n) => notFound(n, '이 시스템의 스케줄러는 PBS입니다. 제출 qsub, 조회 qstat, 취소 qdel 을 씁니다.'));
      def('qalter qhold qrls qrerun qmove qsig', (a, c, n) => fail(hint(n + ' 명령은 이 연습장에서 지원하지 않습니다. 제출·조회·취소는 qsub · qstat · qdel 을 씁니다.')));
      def('sim-wait', async a => { const min = Math.min(600, Math.max(1, Number(a[0]) || 1)); await self.advance(min * 60); return ok('(연습) 가상 시간 ' + min + '분이 지났습니다.\n'); });
      // ── PBS ──
      def('qsub', async (a, c) => {
        const p = H.pbs.parseQsubArgs(a.slice());
        if (p.error) return fail(p.error + '\nusage: qsub [-N name] [-q queue] [-l resource_list] [-o path] [-e path] [-j oe] [-J range] [-I] script\n', 2);
        if (p.opts.version) return ok('pbs_version = 2022.1.3 (교육용 모의)\n');
        if (p.opts.I) return fail(hint('대화형 작업(qsub -I)은 다른 명령과 섞지 말고 한 줄에 단독으로 실행하세요.'));
        if (ctx.batch) return fail(hint('작업 스크립트 안에서 다시 qsub 하지 않습니다(이 연습장에서는 막아 둠).'));
        const name = p.rest[0]; let src;
        if (name) { const sp = norm(name, c.cwd); if (!(sp in self.files)) return fail("qsub: script file:: No such file or directory\n" + hint(name + ' 파일이 지금 폴더(' + c.cwd + ')에 없습니다. ls 로 이름을 확인합니다. (쌍점 두 개는 실제 PBS 의 문구 그대로입니다.)')); src = self.files[sp]; }
        else return fail(hint('제출할 스크립트 파일을 지정하세요 (예: qsub job_basic.pbs)'), 2);
        if (/\r/.test(src)) return fail('qsub: script contains cr, \\r, characters. Remove them with dos2unix.\n');
        const r = cl.submit({ user: USER, home: HOME, workdir: c.cwd, scriptName: name, scriptText: String(src), argv: a.slice(), env: Object.fromEntries(Object.entries(c.env instanceof Map ? Object.fromEntries(c.env) : c.env || {})), host: ctx.host(), isDir: q => self.dirs.has(q) });
        if (r.error) return fail(r.error + '\n' + (/Unknown queue/.test(r.error) ? hint('큐 목록과 한도는 qstat -q 로 봅니다(debug·normal·long).') : /violates/.test(r.error) ? hint('큐 한도는 qstat -q 로 확인합니다. 노드당 코어는 64개, 메모리는 256GB입니다.') : ''));
        self.flags.submitted = true; self.submits = (self.submits || []).concat({ seq: r.job.seq, name: r.job.name, script: norm(name, c.cwd), text: String(src), at: self.virtual, array: !!r.job.array });
        await cl.tick();
        const blank = String(src).split('\n').some(l => !/^\s*#/.test(l) && /(^|\s)__(\s|$)/.test(l.replace(/#.*$/, '')));
        return ok(cl.jobId(r.job) + '\n' + (blank ? hint('스크립트에 채우지 않은 빈칸(__)이 남아 있습니다. 이대로는 그 줄의 명령이 실패합니다(작업은 접수되지만 곧 오류로 끝남). 편집기(nano)로 빈칸을 채운 뒤 다시 제출하세요.') : ''));
      });
      def('qstat', async a => {
        await cl.tick(); const o = { ids: [] };
        for (let i = 0; i < a.length; i++) { const x = a[i]; if (x === '--version') return ok('pbs_version = 2022.1.3 (교육용 모의)\n');
          if (x[0] === '-' && x.length > 1) { for (let k = 1; k < x.length; k++) { const f = x[k]; if (f === 'u') { o.user = x.slice(k + 1) || a[++i]; if (!o.user) return fail("qstat: option requires an argument -- 'u'\n", 2); break; } else if ('xHafQqBnstJw1'.includes(f)) o[f === 'H' ? 'x' : f === 'J' ? 't' : f] = true; else return fail("qstat: invalid option -- '" + f + "'\nusage: qstat [-f] [-x] [-t] [-u user] [-Q] [-q] [job_id...]\n", 2); } }
          else o.ids.push(x); }
        if (o.Q) return ok(cl.qstatQueues()); if (o.q) { self.flags.qstatQ = true; return ok(cl.queueLimits()); }
        const r = cl.qstat(o); self.flags.qstat = true; if (o.user) self.flags.qstatUser = true; if (o.f) self.flags.qstatFull = true;
        return { stdout: r.out, stderr: r.err, exitCode: r.code };
      });
      def('qdel', async a => {
        const ids = a.filter(x => x[0] !== '-'); let err = '', code = 0;
        if (!ids.length) return fail('usage:\n\tqdel [-W force] job_identifier...\n', 2);
        for (const id of ids) { const r = await cl.del(id, USER); if (r.error) { err += r.error + '\n'; code = /Unknown/.test(r.error) ? 153 : 35; } else self.flags.qdel = true; }
        return { stdout: '', stderr: err, exitCode: code };
      });
      def('pbsnodes', async a => { await cl.tick(); const names = a.filter(x => x[0] !== '-'); if (!a.length) return fail('usage:\tpbsnodes [-a | node ...]\n', 2); return ok(cl.pbsnodes(names)); });
      // ── ALPS ──
      def('aprun', (a, c) => self.aprun(a, c, ctx, sleepFor));
      def('mpirun mpiexec srun', (a, c, n) => notFound(n, '이 시스템은 ALPS 환경입니다. 계산 노드 실행은 aprun 을 씁니다.'));
      def('apstat', async a => { await cl.tick(); if (ctx.job() && ctx.batch) ctx.job().liveApps = ctx.apps; const ui = a.indexOf('-u'); self.flags.apstat = true; const out = cl.apstat(a.includes('-r') ? 'r' : '', ui >= 0 ? a[ui + 1] : ''); if (/python3|Rscript/.test(out)) self.flags.apstatLive = (self.flags.apstatLive || 0) + 1; return ok(out); });
      def('apkill', async a => { await cl.tick(); const id = a.filter(x => x[0] !== '-')[0]; if (!id) return fail('usage: apkill [-signal] apid\n', 2); const r = cl.apkill(id); if (r.error) return fail(r.error + '\n'); self.flags.apkill = true; return ok(''); });
      def('man', a => { if (!a.length) return fail('What manual page do you want?\n'); return ok(hint(a[0] + ': 설명서(man)는 이 연습장에 없습니다. help 와 화면의 해설 창을 보세요.')); });
      return list;
    }

    /* 모의 실행 파일: 모듈(라이브러리) 확인 → 계산 노드 여부 → 출력. 랭크 0만 출력한다(실제 MPI 프로그램의 흔한 모양). */
    async program(name, needs, args, c, ctx, sleepFor) {
      const pe = ctx.pe, rank = pe ? pe.rank : 0, size = pe ? pe.size : 1, env = c.env instanceof Map ? Object.fromEntries(c.env) : (c.env || {});
      const modules = ctx.modules();
      if (needs.includes('openmpi') && !modules.some(m => m.startsWith('openmpi/'))) {
        if (pe && rank) return fail('', 127);
        return fail('./' + name + ': error while loading shared libraries: libmpi.so.40: cannot open shared object file: No such file or directory\n', 127);
      }
      const P = PROGRAMS[name] || { mpi: needs.includes('openmpi'), sec: 30, mem: 1 };
      if (!pe && P.mpi && ctx.job() && ctx.batch) return fail(hint(name + '는 MPI 프로그램이라 작업 안에서도 aprun 으로 실행합니다(예: aprun -n 64 -N 64 ./' + name + ').'));
      if (!pe && !ctx.job() && (PROGRAMS[name])) return ok(hint('로그인 노드에서 계산 프로그램을 직접 실행했습니다. 로그인 노드는 여러 사람이 같이 쓰는 입구라, 계산은 PBS 작업(qsub) 안에서 aprun 으로 실행합니다.') + name + ': (모의) 로그인 노드 실행은 생략합니다.\n');
      const input = args.find(x => /\.dat$/.test(x));
      if (input && !(norm(input, c.cwd) in this.files)) return rank ? fail('', 2) : fail(name + ': Error: cannot open input file ' + input + '\n', 2);
      if (pe && rank) return ok(sleepFor(P.sec));
      if (name.startsWith('user:')) {
        const src = name.slice(5).split(',').map(p => this.files[p] || '').join('\n'), m = /printf\s*\(\s*"((?:\\.|[^"\\])*)"/.exec(src);
        let s = m ? m[1].replace(/\\n/g, '\n').replace(/\\t/g, '\t') : 'program finished\n'; let i = 0; s = s.replace(/%d/g, () => String([rank, size][i++] ?? 0));
        return ok((pe ? s.repeat(1) : s) + sleepFor(5));
      }
      const omp = Number(env.OMP_NUM_THREADS || 1), lines = [];
      lines.push(name + ' (교육용 모의 출력) — ' + (P.about || ''));
      lines.push('MPI ranks: ' + size + ', OMP_NUM_THREADS: ' + omp + (pe ? ', aprun -d ' + pe.depth : '') + ', nodes: ' + (pe ? pe.nodes : 1));
      if (pe && P.omp && omp !== pe.depth) lines.push('(연습 안내) OMP_NUM_THREADS(' + omp + ')와 aprun -d(' + pe.depth + ') 값이 다릅니다. 같게 맞추면 스레드가 코어에 정확히 배치됩니다.');
      if (input) lines.push('input: ' + input);
      for (let s = 1; s <= 5; s++) lines.push('Step ' + s + '/5 done');
      lines.push('Result: energy=-152.' + String(331 + (input ? Number((/(\d+)/.exec(input) || [0, 0])[1]) : 0)).padStart(3, '0'));
      return ok(lines.join('\n') + '\n' + sleepFor(P.sec));
    }
    /* aprun: 교재 3.3 옵션(-n -N -d -S -j -cc). 예약보다 크면 교재 3.5 오류 3, 노드 메모리를 넘으면 오류 2. */
    async aprun(a, c, ctx, sleepFor) {
      const cl = this.cluster; let pes = 1, perNode = 0, depth = 1, hyper = 1, perSocket = 0, i = 0;
      for (; i < a.length; i++) {
        const x = a[i]; const num = () => { const v = x.length > 2 && /^-[nNdjS]/.test(x) ? x.slice(2) : a[++i]; if (!/^\d+$/.test(String(v)) || Number(v) < 1) throw Error("aprun: '" + x.slice(0, 2) + "' option requires a positive integer"); return Number(v); };
        try {
          if (/^-n/.test(x)) pes = num(); else if (/^-N/.test(x)) perNode = num(); else if (/^-d/.test(x)) depth = num(); else if (/^-j/.test(x)) hyper = num(); else if (/^-S/.test(x)) perSocket = num();
          else if (x === '-cc' || x === '-L' || x === '-m' || x === '-e') i++;
          else if (x === '-q' || x === '-b' || x === '-B' || x === '-ss') { /* 읽고 넘긴다 */ }
          else if (x === '--version' || x === '-V') return ok('aprun (ALPS) 6.6.59 (교육용 모의)\n');
          else if (x[0] === '-') return fail('aprun: invalid option -- ' + x + '\n');
          else break;
        } catch (e) { return fail(e.message + '\n'); }
      }
      const cmd = a.slice(i);
      if (!cmd.length) return fail('Usage: aprun [-n pes] [-N pes_per_node] [-d depth] [-S pes_per_numa] [-j cpus_per_cu] [-cc cpu_list] executable [args...]\n');
      const job = ctx.job();
      if (!job) return fail('aprun: Error: no batch reservation found (aprun은 PBS 작업 안에서만 실행할 수 있습니다)\n' + hint('계산 노드 실행은 qsub 으로 제출한 작업 스크립트 안이나 qsub -I 대화형 작업 안에서 합니다.'));
      if (ctx.pe) return fail('aprun: cannot be nested\n');
      const cpn = job.ncpus * hyper, nppn = perNode || Math.max(1, Math.floor(cpn / depth));
      if (nppn * depth > cpn || Math.ceil(pes / nppn) > job.select || pes * depth > job.select * cpn || (perSocket && perSocket * 2 < nppn))
        return fail("aprun: Claim exceeds reservation's node-count\n" + hint('요청한 자원(#PBS -l select=' + job.select + ':ncpus=' + job.ncpus + ')보다 큰 배치입니다. -n·-N·-d 를 줄이거나 select 노드 수를 늘립니다.'));
      const prog = cmd[0].split('/').pop(), P = PROGRAMS[prog];
      const nodesUsed = Math.ceil(pes / nppn);
      if (P && P.mem * nppn > this.cluster.memPerNode) {
        ctx.oom = true; const apid = ++cl.apid; ctx.apps.push({ apid, pes, nodes: nodesUsed, cmd: prog, v0: ctx.vt, v1: ctx.vt + 30, killed: true });
        return fail('_pmiu_daemon(SIGCHLD): [NID ' + String(job.nodes[0] || 'nid00142').replace(/^nid/, '') + '] Process 12 exited with signal 9 (Killed)\nApplication ' + apid + ' exit codes: 137\n', 137);
      }
      const line = cmd.map(shq).join(' '); let out = '', err = '', code = 0; const base = ctx.vt; let maxVt = base;
      const runs = Math.min(pes, 4); // 랭크 0만 출력하므로 앞의 몇 개만 실제로 돌리고 나머지는 같다고 본다
      for (let pe = 0; pe < runs; pe++) {
        ctx.pe = { rank: pe, size: pes, node: job.nodes[Math.floor(pe / nppn)] || job.nodes[0], depth, nodes: nodesUsed }; ctx.vt = base;
        let r; try { r = await c.exec('export ALPS_APP_PE=' + pe + '; ' + line, { cwd: c.cwd }); } finally { ctx.pe = null; }
        if (r.exitCode === 127 && /command not found|No such file/.test(r.stderr || '') && !/libmpi/.test(r.stderr || '') && !/^(python3?|Rscript|R)$/.test(prog)) { return fail('aprun: file ' + cmd[0] + ' not found\n' + hint('지금 폴더(' + c.cwd + ')에 ' + cmd[0] + '이(가) 없습니다. 작업 스크립트라면 cd $PBS_O_WORKDIR 를 먼저 했는지 확인합니다.'), 1); }
        out += String(r.stdout || '').replace(MARK, ''); err += r.stderr || ''; if (r.exitCode) code = r.exitCode; maxVt = Math.max(maxVt, ctx.vt);
        if (ctx.killed || code) break;
      }
      ctx.vt = maxVt; const apid = ++cl.apid;
      ctx.apps.push({ apid, pes, nodes: nodesUsed, cmd: prog, v0: base, v1: maxVt, depth, perNode: nppn });
      this.flags.aprun = true; this.aprunLog = (this.aprunLog || []).concat({ job: job.seq, sub: job.index, pes, perNode: nppn, depth, hyper, perSocket, prog, omp: Number(((c.env instanceof Map ? Object.fromEntries(c.env) : c.env) || {}).OMP_NUM_THREADS || 0), interactive: !ctx.batch, code });
      if (code) err += 'Application ' + apid + ' exit codes: ' + code + '\n';
      if (!code) out += 'Application ' + apid + ' resources: utime ~' + Math.round((maxVt - base) * pes) + 's, stime ~1s, Rss ~' + (28000 + 512 * pes) + ', inblocks ~' + (1200 * pes) + ', outblocks ~' + (40 * pes) + '\n';
      return { stdout: out + (ctx.batch && maxVt > base ? mark(maxVt - base) : ''), stderr: err, exitCode: code };
    }
    /* 0.16.0(D043): 공용 저장소의 10GB 파일을 cat·less·cp·mv 등으로 통째로 다루면 실행하지 않고 경고한다(교재 4.1, 설계서 실전 1단계).
       반환: 경고 글자(실행 안 함) 또는 null(그대로 실행). head·tail·wc·ls·python3·Rscript 등은 그대로. */
    hugeGuard(sh, line) {
      const huge = Object.keys(this.meta).filter(p => this.meta[p] && this.meta[p].huge);
      if (!huge.length) return null;
      const words = String(line).split(/[|;&]+/).map(x => x.trim().split(/\s+/));
      for (const w of words) {
        const cmd = (w[0] || '').replace(/^.*\//, ''); if (!/^(cat|tac|less|more|cp|mv|rsync|scp|nano|vi|vim|sort|uniq|paste)$/.test(cmd)) continue;
        const hit = w.slice(1).filter(x => x[0] !== '-').map(x => norm(x.replace(/^~(?=\/|$)/, HOME), sh.cwd)).find(x => huge.some(h => h === x || (x.includes('*') && new RegExp('^' + x.replace(/[.+^${}()|[\]\\]/g, '\\$&').replace(/\*/g, '[^/]*') + '$').test(h)) || h.startsWith(x + '/')));
        if (!hit) continue;
        this.flags.hugeWarned = (this.flags.hugeWarned || 0) + 1;
        if (/^(cp|mv|rsync|scp)$/.test(cmd)) return '(연습 경고) 공용 저장소의 파일은 하나가 10GB(5개 합 50GB)입니다. 홈·스크래치로 복사하면 용량(쿼터)을 넘기고 저장 장치에 큰 부하를 줍니다.\n' + hint('복사하지 말고 공용 경로를 그대로 읽습니다(head -n 4 로 확인, 스크립트에는 경로만 넘김). 이 명령은 실행하지 않았습니다.');
        return '(연습 경고) ' + hit.split('/').pop() + ' 은(는) 10GB 파일입니다. ' + cmd + ' 으로 통째로 열면 터미널이 멈추고 로그인 노드에 부담을 줍니다.\n' + hint('앞부분만 보려면 head -n 4 ' + hit + ' 을 씁니다(교재 4.1). 이 명령은 실행하지 않았습니다.');
      }
      return null;
    }
    // 미리 띄운 프로세스(코스 A 2.4 폭주 프로세스·코스 B 2단계 heavy_iris_load.py). 다른 세션(pts/1)에서 띄운 것으로 보인다.
    spawnPreset(o) { const pid = o.pid || this.nextPid++; this.procs.push({ pid, ppid: o.ppid || 3001, user: USER, cmd: o.cmd, full: o.cmd, start: -Math.abs(o.age || 1800), end: Infinity, state: 'R', shell: null, n: 0, nohup: true, tty: o.tty || 'pts/1', cpu: o.cpu, mem: o.mem, rss: o.rss, preset: true }); return pid; }
    /* 0.15.0(D042): 진짜 실행(Python·R). 홈·작업 공간·/tmp의 글자 파일을 넘기고, 새로 생기거나 바뀐 파일을 되받는다(PNG는 그림 파일).
       작업 안(ctx.batch)이면 실행 한 번에 가상 20초 + 스크립트가 쉰 시간(time.sleep)을 작업 시간에 더한다. */
    async liveRun(lang, a, c, ctx, sleepFor, n) {
      const env = Object.assign({}, c.env instanceof Map ? Object.fromEntries(c.env) : (c.env || {}));
      // matplotlib·글꼴 캐시가 학습자 홈(~/.cache·~/.config)에 생기지 않게 홈 밖(/opt, 되받지 않음)으로.
      if (!env.MPLCONFIGDIR) env.MPLCONFIGDIR = '/opt/.hpc-mpl'; if (!env.XDG_CACHE_HOME) env.XDG_CACHE_HOME = '/opt/.hpc-cache'; if (!env.XDG_CONFIG_HOME) env.XDG_CONFIG_HOME = '/opt/.hpc-config';
      const epoch = this.epoch;
      let path, args;
      if (lang === 'python' && a[0] === '-c') { path = '/tmp/.hpc_c_' + (++this.clock) + '.py'; this.put(path, String(a[1] || '')); args = a.slice(2); }
      else if (lang === 'r' && a[0] === '-e') { const ex = []; let i = 0; for (; i < a.length && a[i] === '-e'; i += 2) ex.push(String(a[i + 1] || '')); path = '/tmp/.hpc_e_' + (++this.clock) + '.R'; this.put(path, ex.join('\n') + '\n'); args = a.slice(i); }
      else { path = norm(a[0], c.cwd); args = a.slice(1); if (!(path in this.files)) return lang === 'python' ? fail(n + ": can't open file '" + path + "': [Errno 2] No such file or directory\n", 2) : fail("Fatal error: cannot open file '" + a[0] + "': No such file or directory\n", 2); }
      const roots = [HOME, SCRATCH, '/tmp', '/data/shared'], files = {};
      for (const [p, t] of Object.entries(this.files)) { const k = this.meta[p]?.kind; if (k === 'binary' || k === 'archive' || k === 'png' || t.length > 2000000) continue; if (roots.some(r => p.startsWith(r + '/'))) files[p] = t; }
      const dirs = [...this.dirs].filter(d => roots.some(r => d.startsWith(r + '/')));
      const first = !(this.live.used && this.live.used[lang]);
      const name = lang === 'python' ? 'Python ' + RT_VERSION.python : 'R ' + RT_VERSION.r;
      if (first && this.onRuntime) this.onRuntime({ state: 'loading', lang, text: name + ' 실행 준비 중… 이 탭에서 처음 한 번은 런타임(수십 MB)을 받느라 수십 초 걸릴 수 있습니다. 멈추려면 Ctrl+C.' });
      const h = this.live.run({ lang, path, args, cwd: c.cwd, env }, files, roots, dirs);
      this.liveCurrent = h; let r;
      try { r = await h.promise; } finally { if (this.liveCurrent === h) this.liveCurrent = null; if (this.onRuntime) this.onRuntime({ state: 'idle', lang }); }
      if (epoch !== this.epoch) return { stdout: '', stderr: '', exitCode: 130 }; // 그사이 미션을 옮김: 결과를 버린다
      if (r.state === 'cancelled') return { stdout: '', stderr: r.output === '^C' ? '^C\n' + (lang === 'python' ? 'KeyboardInterrupt\n' : '') : '', exitCode: 130 }; // 0.16.6: 멈췄음을 보여 준다
      if (r.state === 'timeout') return fail(r.output + '\n', 124);
      if (r.state === 'failed') return fail(hint(name + '을(를) 준비하지 못했습니다: ' + (r.error || '알 수 없는 오류') + ' — 새로고침 뒤 다시 해 보세요.'), 1);
      const denied = [], changed = this.liveFiles(r.files || [], denied);
      if (denied.length && !r.exit) { r.exit = 1; r.stderr = (r.stderr || '') + (lang === 'python' ? 'PermissionError: [Errno 13] Permission denied: ' + JSON.stringify(denied[0]).replace(/"/g, "'") + '\n' : 'Error in file(file, "wt") : cannot open the connection\nIn addition: cannot open file ' + JSON.stringify(denied[0]).replace(/"/g, "'") + ': Permission denied\n') + hint('공용 저장소는 읽기 전용입니다. 결과는 /scratch/user01 아래(예: /scratch/user01/iris_out)에 저장합니다.'); }
      if (changed.length) this.flags['live:' + lang] = (this.flags['live:' + lang] || 0) + 1;
      this.liveLog = (this.liveLog || []).concat({ lang, path, cwd: c.cwd, exit: r.exit, job: ctx.job() ? ctx.job().seq : null, batch: !!ctx.batch, rank: ctx.pe ? ctx.pe.rank : null, pes: ctx.pe ? ctx.pe.size : null, wrote: changed, stdout: String(r.output || '').slice(0, 4000) }).slice(-60);
      if (lang === 'python' && /EOFError: EOF when reading a line/.test(r.stderr || '')) r.stderr += hint('연습장의 Python 은 input() 으로 키보드 입력을 받지 못합니다(작업으로 제출한 프로그램도 같습니다). 값은 명령 인자(sys.argv)나 파일로 넘깁니다.');
      if (lang === 'r' && /readline|readLines\(.?stdin/.test(this.files[path] || '') && !r.exit && !ctx.batch) r.stderr = (r.stderr || '') + hint('연습장의 R 은 키보드 입력(readline)을 받지 못합니다. 값은 commandArgs() 나 파일로 넘깁니다.');
      const extra = ctx.batch ? sleepFor(150 + (Number(r.slept) || 0)) : ''; // 배치 안 한 번 = 가상 150초(10GB 파티션 연출 — 실행 중 R 상태를 qstat·apstat 으로 볼 수 있게)
      let pre = first ? hint(name + ' 준비 완료(브라우저 안 연습용 실행, 서버로 보내지 않음).') : '';
      if (pre && this.onRuntime) { this.onRuntime({ state: 'ready', lang, text: pre.replace(/\n$/, '') }); pre = ''; }
      return { stdout: String(r.output || '') + extra, stderr: pre + String(r.stderr || ''), exitCode: Number(r.exit) || 0 };
    }
    // 진짜 실행이 만든 파일을 연습장 파일로 넣는다(쓸 수 있는 곳만). PNG는 그림(meta.kind='png', 이 탭 안 blob 주소).
    liveFiles(list, denied = []) {
      const done = [];
      for (const f of list) {
        const p = norm(f.path); if (/^\/tmp\/\.hpc_[ce]_/.test(p)) continue; if (!this.writable(p)) { if (!(p in this.files) || this.files[p] !== f.text) denied.push(p); continue; }
        const parts = p.split('/').filter(Boolean); let cur = ''; for (const x of parts.slice(0, -1)) { cur += '/' + x; this.dirs.add(cur); }
        try {
          if (typeof f.text === 'string') this.put(p, f.text);
          else { const old = this.meta[p]; if (old && old.url && old.url !== f.url) { try { URL.revokeObjectURL(old.url); } catch (_) {} } this.put(p, '(' + (f.kind === 'png' ? 'PNG 그림' : '이진') + ' 파일 — 글자로 볼 수 없습니다. SFTP 칸에서 열어 봅니다.)\n'); this.meta[p] = { kind: f.kind === 'png' ? 'png' : 'data', url: f.url || null, bytes: f.bytes || 0 }; }
          done.push(p);
        } catch (e) { /* 연습 파일 상한 */ }
      }
      return done;
    }
    interrupt() { if (this.liveCurrent) { this.liveCurrent.cancel('user'); return true; } return false; }
    /* 모의 python3(superfarm 을 불러오기 전의 시스템 python3 흉내). 글자와 숫자 계산식의 print, range 반복, time.sleep 만 흉내 낸다.
       0.16.6(자유 실습 한계 실험, 사용자 결정 A안): 흉내 낼 수 없는 줄(변수·함수 계산, if·def·while, input 등)을 만나면
       틀린 답을 내지 않고 거기서 멈춰 안내한다. 분석 패키지 import 는 -c 에서도 ModuleNotFoundError.
       돌려주는 값: {stdout, stderr, exitCode}. */
    fakePython(src, argv, inline, file) {
      const out = []; let stop = null, k = 0;
      const SPLIT = /,(?=(?:[^"']*["'][^"']*["'])*[^"']*$)/, SIMPLE = /^(import\s+[\w., ]+|from\s+[\w.]+\s+import\s+[\w., *]+|time\.sleep\([\d.]+\)|pass)$/;
      const rows = inline ? String(src).split(/\n|;(?=(?:[^"']*["'][^"']*["'])*[^"']*$)/) : String(src).split('\n');
      // print 의 인자 하나: 글자, 숫자 계산식, 반복 변수가 든 숫자 계산식(i, i + 1 …). 그 밖은 null(흉내 낼 수 없음).
      const arg = (x, vars) => { x = x.trim(); const q = /^(f?)(["'])(.*)\2$/.exec(x); if (q) return q[1] && /[{}]/.test(q[3]) ? null : q[3]; let y = x; for (const n of Object.keys(vars)) y = y.replace(new RegExp('\\b' + n + '\\b', 'g'), String(vars[n])); const v = pyArith(y); return v === y && !/^\d+(\.\d+)?$/.test(y) ? null : v; };
      // 돌려주는 값: 찍을 글자 / null(흉내 낼 수 없는 print) / undefined(print 가 아님)
      const print = (l, vars) => { const m = /^print\((.*)\)\s*$/.exec(l); if (!m) return undefined; const parts = m[1].trim() ? m[1].split(SPLIT).map(x => arg(x, vars)) : ['']; return parts.includes(null) ? null : parts.join(' '); };
      while (k < rows.length && !stop) {
        const raw = rows[k], l = raw.trim(), no = ++k; if (!l || l.startsWith('#')) continue;
        if (!inline && /^\s/.test(raw)) { stop = { line: l }; break; }
        const pk = /^(?:import|from)\s+(pandas|numpy|matplotlib|sklearn|scipy|seaborn)\b/.exec(l);
        if (pk) { stop = { mod: pk[1], no: inline ? 1 : no }; break; }
        // for 변수 in range(N): 들여 쓴 몸통(print·time.sleep·pass)을 순서대로 N번. 그 밖의 반복·겹친 반복은 흉내 내지 않는다.
        const f = /^for\s+(\w+)\s+in\s+range\((\d+)\)\s*:\s*(.*)$/.exec(l);
        if (f) {
          const body = []; if (f[3]) body.push(f[3]); else while (k < rows.length && (!rows[k].trim() || /^\s/.test(rows[k]))) { const b = rows[k++].trim(); if (b && !b.startsWith('#')) body.push(b); }
          const N = Number(f[2]); if (!body.length || N * body.length > 2000) { stop = { line: l }; break; }
          for (let v = 0; v < N && !stop; v++) for (const b of body) { if (SIMPLE.test(b)) continue; const p = print(b, { [f[1]]: v }); if (p == null) { stop = { line: b }; break; } out.push(p); }
          continue;
        }
        const p = print(l, {}); if (p === null) { stop = { line: l }; break; } if (p !== undefined) { out.push(p); continue; }
        if (SIMPLE.test(l)) continue;
        stop = { line: l };
      }
      const text = out.join('\n') + (out.length ? '\n' : '');
      if (!stop) return { stdout: text, stderr: '', exitCode: 0 };
      if (stop.mod) return { stdout: text, stderr: 'Traceback (most recent call last):\n  File "' + (file || '<string>') + '", line ' + stop.no + ', in <module>\nModuleNotFoundError: No module named \'' + stop.mod + '\'\n' + hint('시스템 python3(3.9)에는 분석 패키지가 없습니다. module use ~/modulefiles → module load superfarm 뒤에 실행합니다(교재 4.1).'), exitCode: 1 };
      return { stdout: text, stderr: hint('여기서 멈췄습니다: ' + (stop.line.length > 60 ? stop.line.slice(0, 60) + '…' : stop.line)) + hint('모듈을 불러오기 전의 python3 는 모의입니다 — 글자와 숫자 계산식의 print, range 반복만 흉내 내고, 변수·함수·조건문은 계산하지 않습니다. module use ~/modulefiles → module load superfarm 뒤에는 진짜 Python 으로 실행됩니다.'), exitCode: 1 };
    }
    /* tar(교재 2.2-3): -c(묶기) -x(풀기) -t(목록) -z -v -f. 묶음은 엔진에 목록으로 둔다(글자로는 볼 수 없는 압축 파일). */
    async tar(a, c) {
      let flags = '', file = null, base = null; const names = [];
      // 0.16.0: -C 폴더(그 폴더 기준으로 묶기·풀기 — 설계서 실전 6단계 tar -czvf … -C /scratch/user01/iris_out .)
      for (let i = 0; i < a.length; i++) { const x = a[i]; if (x === '-C' || x === '--directory') { base = a[++i]; continue; } if (/^--directory=/.test(x)) { base = x.slice(12); continue; } if (/^-?[cxtzvfj]+$/.test(x) && i === 0 && !x.startsWith('./')) flags += x.replace(/^-/, ''); else if (/^-[cxtzvf]+$/.test(x)) flags += x.slice(1); else names.push(x); }
      if (base !== null) { const b = norm(String(base).replace(/^~(?=\/|$)/, HOME), c.cwd); if (!this.dirs.has(b)) return fail('tar: ' + base + ': Cannot open: No such file or directory\ntar: Error is not recoverable: exiting now\n', 2); c = Object.assign({}, c, { cwd: b, origCwd: c.cwd }); }
      if (flags.includes('f')) { file = names.shift(); if (!file) return fail("tar: option requires an argument -- 'f'\n", 2); }
      const mode = ['c', 'x', 't'].filter(k => flags.includes(k));
      if (mode.length !== 1) return fail("tar: You must specify one of the '-Acdtrux', '--delete' or '--test-label' options\nTry 'tar --help' or 'tar --usage' for more information.\n", 2);
      if (!file) return fail(hint('이 연습장에서는 -f 묶음파일 을 꼭 씁니다(예: tar -czvf results.tar.gz ./results/).'), 2);
      const v = flags.includes('v'), ap = norm(file, c.origCwd || c.cwd);
      if (mode[0] === 'c') {
        if (!names.length) return fail('tar: Cowardly refusing to create an empty archive\n', 2);
        const entries = [], listed = []; let stripped = false;
        for (const n of names) {
          const p = norm(n, c.cwd); if (!this.dirs.has(p) && !(p in this.files)) return fail('tar: ' + n + ': Cannot stat: No such file or directory\ntar: Exiting with failure status due to previous errors\n', 2);
          if (/^\//.test(n)) stripped = true; // 0.16.9: 묶음 안 이름에서는 앞의 / 를 뗀다(실제 tar 와 같다)
          const rel = n.replace(/^\.\//, '').replace(/^\/+/, '').replace(/\/$/, ''), shown = n.replace(/\/$/, '');
          const all = [p, ...[...this.dirs].filter(d => d.startsWith(p + '/')), ...Object.keys(this.files).filter(f => f.startsWith(p + '/'))].sort();
          for (const q of [...new Set(all)]) { const r = (shown === '.' ? '.' : (n.startsWith('./') ? './' : '') + rel) + q.slice(p.length) + (this.dirs.has(q) ? '/' : ''); if (q === ap) continue; entries.push({ rel: r.replace(/^\.\/\.\//, './'), dir: this.dirs.has(q), text: this.files[q] ?? null, meta: this.meta[q] ? JSON.parse(JSON.stringify(this.meta[q])) : null }); listed.push((/^\//.test(n) ? '/' : '') + r); }
        }
        if (!this.writable(ap)) return fail('tar: ' + file + ': Cannot open: Permission denied\n', 2);
        this.put(ap, '(gzip 압축 파일 — 글자로 볼 수 없습니다. 목록은 tar -tzvf ' + file + ')\n'); this.meta[ap] = { kind: 'archive', entries, bytes: 180 + entries.reduce((s, x) => s + Math.ceil((x.meta && x.meta.bytes && x.meta.kind !== 'archive' ? x.meta.bytes : bytes(x.text || '')) / (x.meta && x.meta.kind === 'png' ? 1 : 3)) + 60, 0) };
        this.flags.tarCreated = true;
        return { stdout: v ? listed.join('\n') + '\n' : '', stderr: stripped ? "tar: Removing leading `/' from member names\n" : '', exitCode: 0 };
      }
      if (!(ap in this.files)) return fail('tar (child): ' + file + ': Cannot open: No such file or directory\ntar (child): Error is not recoverable: exiting now\n', 2);
      const m = this.meta[ap]; if (m?.kind !== 'archive') return fail('gzip: stdin: not in gzip format\ntar: Child returned status 1\ntar: Error is not recoverable: exiting now\n', 2);
      if (mode[0] === 't') { this.flags.tarListed = true; return ok(m.entries.map(x => v ? (x.dir ? 'drwxr-xr-x' : '-rw-r--r--') + ' ' + USER + '/' + USER + ' ' + String(x.meta && x.meta.bytes ? x.meta.bytes : bytes(x.text || '')).padStart(6) + ' 2026-11-23 09:30 ' + x.rel : x.rel).join('\n') + '\n'); }
      for (const x of m.entries) { const p = norm(x.rel, c.cwd); if (!this.writable(p)) return fail('tar: ' + x.rel + ': Cannot open: Permission denied\n', 2); if (x.dir) { const parts = p.split('/').filter(Boolean); let cur = ''; for (const y of parts) { cur += '/' + y; this.dirs.add(cur); } } else { const parts = this.parent(p).split('/').filter(Boolean); let cur = ''; for (const y of parts) { cur += '/' + y; this.dirs.add(cur); } this.put(p, x.text || ''); if (x.meta) this.meta[p] = x.meta; } }
      this.flags.tarExtracted = true;
      return ok(v ? m.entries.map(x => x.rel).join('\n') + '\n' : '');
    }
    /* ps·top·kill·pkill(교재 2.4). 로그인 셸(탭마다 bash)과 & 로 띄운 프로세스가 보인다. */
    psRows(ctx) {
      const t0 = '09:12', rows = [];
      for (const s of this.shells) { if (s.connection !== 'connected') continue; rows.push({ pid: s.pid - 1, ppid: 2290, cmd: 'sshd: ' + USER + '@' + s.tty, tty: '?', time: '00:00:00' }); rows.push({ pid: s.pid, ppid: s.pid - 1, cmd: '-bash', tty: s.tty, time: '00:00:00' }); }
      for (const p of this.procs) { if (p.state === 'killed' || (this.virtual >= p.end && p.state !== 'T')) continue; rows.push({ pid: p.pid, ppid: p.shell ? p.shell.pid : (p.ppid || 1), cmd: p.cmd, cpu: p.cpu, mem: p.mem, rss: p.rss, tty: p.shell ? p.shell.tty : (p.tty || '?'), time: '00:0' + Math.min(9, Math.floor((this.virtual - p.start) / 60)) + ':' + String(Math.floor(this.virtual - p.start) % 60).padStart(2, '0'), stat: p.state }); }
      const me = ctx && ctx.sh; rows.push({ pid: this.nextPid + 300, ppid: me && me.pid || 2301, cmd: 'ps', tty: me && me.tty || 'pts/0', time: '00:00:00', self: true });
      return rows.map(r => Object.assign({ stime: t0 }, r));
    }
    ps(a, ctx) {
      const s = a.join(' '), full = /(^|\s)-\w*f/.test(s) || /\baux\b/.test(s), rows = this.psRows(ctx).filter(r => /(-e|-u|aux|-A)/.test(s) || r.tty !== '?' || /^-?bash|ps$/.test(r.cmd));
      this.flags.ps = true; if (/-u\s*user01/.test(s)) this.flags.psUser = true;
      if (/\baux\b/.test(s)) return 'USER         PID %CPU %MEM    VSZ   RSS TTY      STAT START   TIME COMMAND\n' + rows.map(r => USER.padEnd(9) + String(r.pid).padStart(7) + (r.cpu != null ? String(r.cpu.toFixed(1)).padStart(5) + String((r.mem || 0).toFixed(1)).padStart(5) : r.cmd.startsWith('python') ? ' 98.7  0.3' : '  0.0  0.0') + (r.rss ? ' 69206016 ' + String(r.rss) + ' ' : '  25040  4980 ') + r.tty.padEnd(8) + ' ' + (r.stat === 'T' ? 'T' : r.cmd.startsWith('python') ? 'R' : 'Ss') + '   ' + r.stime + '   ' + r.time.slice(3) + ' ' + r.cmd).join('\n') + '\n';
      if (full) return 'UID          PID    PPID  C STIME TTY          TIME CMD\n' + rows.map(r => USER.padEnd(8) + String(r.pid).padStart(8) + String(r.ppid).padStart(8) + (r.cmd.startsWith('python') ? ' 98 ' : '  0 ') + r.stime + ' ' + r.tty.padEnd(8) + '  ' + r.time + ' ' + r.cmd).join('\n') + '\n';
      return '    PID TTY          TIME CMD\n' + rows.filter(r => r.tty !== '?').map(r => String(r.pid).padStart(7) + ' ' + r.tty.padEnd(8) + ' ' + r.time + ' ' + r.cmd.split(' ')[0].replace(/^-/, '')).join('\n') + '\n';
    }
    top(a, n) {
      const rows = this.psRows(null).filter(r => !r.self), py = rows.filter(r => r.cmd.startsWith('python')).length;
      let s = 'top - 09:' + String(30 + Math.floor(this.virtual / 60) % 30).padStart(2, '0') + ':12 up 41 days,  3:02, 23 users,  load average: ' + (1.2 + py).toFixed(2) + ', 1.10, 1.05\nTasks: ' + (180 + rows.length) + ' total,   ' + (1 + py) + ' running, ' + (179 + rows.length - py) + ' sleeping,   0 stopped,   0 zombie\n%Cpu(s): ' + (1.5 + py * 1.6).toFixed(1) + ' us,  0.4 sy,  0.0 ni, ' + (97.9 - py * 1.6).toFixed(1) + ' id,  0.0 wa,  0.1 hi,  0.1 si,  0.0 st\nMiB Mem : 257279.9 total, 200703.9 free,  38912.0 used,  17664.0 buff/cache\nMiB Swap:   4096.0 total,   4096.0 free,      0.0 used. 216064.0 avail Mem\n\n    PID USER      PR  NI    VIRT    RES    SHR S  %CPU  %MEM     TIME+ COMMAND\n';
      s += rows.map(r => String(r.pid).padStart(7) + ' ' + USER.padEnd(9) + ' 20   0  ' + (r.cpu != null ? ' 69206016 ' + (r.rss ? (r.rss / 1048576).toFixed(1) + 'g' : '96512') + '  10240 R ' + r.cpu.toFixed(1).padStart(5) + ' ' + (r.mem || 0).toFixed(1).padStart(5) + '   ' + r.time.slice(3) + '.21 ' : r.cmd.startsWith('python') ? ' 812340  96512  10240 R  99.3   0.0   0:' + r.time.slice(6) + '.21 ' : '  25040   4980   3420 S   0.0   0.0   0:00.03 ') + r.cmd.split(' ')[0].replace(/^-/, '').replace(/^sshd:.*/, 'sshd')).join('\n') + '\n';
      this.flags.top = true;
      return s + (a.includes('-b') ? '' : hint('실제 top은 화면을 계속 새로 그리고 q 를 누르면 끝납니다. 연습장에서는 한 번만 보여 줍니다.'));
    }
    kill(a, ctx) {
      let sig = 'TERM'; const targets = []; const SIG = { 9: 'KILL', 15: 'TERM', 19: 'STOP', 18: 'CONT', 20: 'TSTP', 1: 'HUP', 2: 'INT' };
      for (let i = 0; i < a.length; i++) { const x = a[i]; if (x === '-l') return ok(' 1) SIGHUP\t 2) SIGINT\t 9) SIGKILL\t15) SIGTERM\t18) SIGCONT\t19) SIGSTOP\n'); if (x === '-s') { sig = String(a[++i] || '').replace(/^SIG/, ''); continue; } if (/^-\d+$/.test(x)) { sig = SIG[x.slice(1)] || x.slice(1); continue; } if (/^-[A-Z]+$/.test(x)) { sig = x.slice(1).replace(/^SIG/, ''); continue; } targets.push(x); }
      if (!targets.length) return fail('kill: usage: kill [-s sigspec | -n signum | -sigspec] pid | jobspec ... or kill -l [sigspec]\n', 2);
      let err = '', code = 0; const sh = ctx.sh;
      for (const t of targets) {
        let p = null;
        if (t.startsWith('%')) { p = sh ? this.pickJob(sh, t) : null; if (!p) { err += 'bash: kill: ' + t + ': no such job\n'; code = 1; continue; } }
        else if (/^\d+$/.test(t)) { p = this.procs.find(x => x.pid === Number(t) && x.state !== 'killed' && (this.virtual < x.end || x.state === 'T')); if (!p) { if (this.shells.some(s => s.pid === Number(t) || s.pid - 1 === Number(t))) { err += hint('로그인 셸(bash·sshd)은 연습장에서 끝내지 않습니다.'); code = 1; continue; } err += 'bash: kill: (' + t + ') - No such process\n'; code = 1; continue; } }
        else { err += 'bash: kill: ' + t + ': arguments must be process or job IDs\n'; code = 1; continue; }
        this.signal(p, sig === 'TERM' || sig === 'KILL' || sig === 'STOP' || sig === 'CONT' || sig === 'TSTP' ? sig : 'TERM');
        if (sig === 'KILL') this.flags.kill9 = true;
      }
      return { stdout: '', stderr: err, exitCode: code };
    }
    pkill(a, ctx) {
      let user = null, sig = 'TERM'; const pats = [];
      for (let i = 0; i < a.length; i++) { const x = a[i]; if (x === '-u') user = a[++i]; else if (/^-\d+$/.test(x)) sig = x === '-9' ? 'KILL' : 'TERM'; else if (/^-[A-Z]+$/.test(x)) sig = x.slice(1); else if (x === '-f') continue; else pats.push(x); }
      if (!pats.length && !user) return fail('pkill: no matching criteria specified\nTry `pkill --help\' for more information.\n', 2);
      if (user && user !== USER) return fail('', 1);
      const hits = this.procs.filter(p => p.state !== 'killed' && (this.virtual < p.end || p.state === 'T') && (!pats.length || pats.some(q => p.cmd.includes(q))));
      hits.forEach(p => this.signal(p, sig)); if (hits.length) this.flags.pkill = true;
      return { stdout: '', stderr: '', exitCode: hits.length ? 0 : 1 };
    }

    /* ── 미션 판정·기록 ── */
    ran(re, opt = {}) { return this.log.some(x => re.test(x.line) && (opt.ok ? x.exit === 0 : true) && (!opt.cwd || x.cwd === opt.cwd)); }
    complete(mission) { return !!mission && Array.isArray(mission.steps) && mission.steps.every(s => !!this.check(mission, s.id)); }
    check(mission, stepId) { try { const s = mission.steps.find(x => x.id === stepId); return !!(s && s.test(this)); } catch (_) { return false; } }
    finishedJobs(filter = () => true) { const out = []; for (const j of this.cluster.jobs) { if (j.array) { if (j.state === 'F' && filter(j)) out.push(j); continue; } if (j.state === 'F' && filter(j)) out.push(j); } return out; }
    snapshot(progress = {}) {
      return { schema: 4, plugin: VERSION, mode: this.sandbox ? 'sandbox' : 'guided', missions: Object.fromEntries([...(progress.done || [])].map(id => [id, { doneAt: progress.doneAt?.[id] || null }])), jobs: this.cluster.jobs.map(j => ({ id: this.cluster.jobId(j), state: j.state, exit: j.exit })) };
    }
  }
  /* just-bash 오류 문구 중 연습 한도는 알아보기 쉽게. */
  function korean(s) {
    return String(s).replace(/^bash: (?:EACCES|EPERM): (?:permission denied|operation not permitted), \w+ '(.*)'$/mg, 'bash: $1: Permission denied')
      .replace(/^bash: .*too many iterations \((\d+)\).*$/mg, '(연습 안내) 반복이 $1번을 넘어 멈췄습니다(연습 한도).')
      .replace(/^bash: too many commands executed.*$/mg, '(연습 안내) 실행한 명령이 너무 많아 멈췄습니다(연습 한도).')
      .replace(/^bash: execution exceeded execution deadline.*$/mg, '(연습 안내) 실행 시간이 연습 한도를 넘어 멈췄습니다.')
      .replace(/^tail: invalid option -- 'f'$/mg, "tail: invalid option -- 'f'\n(연습 안내) 연습장의 tail 은 -f(따라가기)를 하지 않습니다. tail -n 20 파일 을 다시 실행해 확인합니다.")
      .replace(/^bash: (\S+): command not available in browser environments.*$/mg, 'bash: $1: command not found');
  }
  Engine.VERSION = VERSION; Engine.PROGRAMS = PROGRAMS; Engine.MODULES = MODULES;
  // 터미널 Tab 완성용 명령 이름(교재 2.6·3.6 모음집 + 연습 도구).
  Engine.COMMANDS = Object.freeze('pwd cd ls mkdir cp mv rm rmdir touch cat head tail less more grep find wc sort uniq cut chmod tar nano vi vim echo export source env printenv ps top free jobs fg bg nohup kill pkill module gcc mpicc python3 bash hostname whoami date history clear exit help qsub qstat qdel pbsnodes aprun apstat apkill sim-wait hint Rscript'.split(' '));
  Engine.PC_FILES = Object.freeze({ 'input.dat': 'mesh=fine\nsteps=5\n', 'notes.txt': '연습용 메모(예시)\n', 'case02.dat': 'case=2\nviscosity=0.02\n' });
  Engine.TEMPLATES = { JOB_BASIC, JOB_OMP, JOB_MPI, JOB_HYBRID, JOB_ARRAY, JOB_BROKEN, SIM_LOG, BASHRC, MAIN_C, PREP_PY, RUN_SH, BUILD_SH };
  H.Engine = Engine;
  H.clean = H.clean || clean;
  if (typeof module !== 'undefined') module.exports = { Engine };
})(typeof window !== 'undefined' ? window : globalThis);
