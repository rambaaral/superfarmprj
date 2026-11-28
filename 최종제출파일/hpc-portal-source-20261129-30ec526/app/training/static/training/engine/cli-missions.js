/* 사용 모의 0.16.0(D043) — 코스 A · 챕터별 명령어 실습(스토리 없음, 독립 미션 12개). 설계서 「HPC 사용 모의 프로그램 시나리오 설계서」 코스 A 표 그대로.
   미션마다 독립된 시작 상태(프리셋)로 시작한다. 판정은 설계서의 「자동 완료 판정 기준」을 결과 상태(폴더·권한·파일·프로세스 표·작업 표·모듈)로 본다.
   결과가 남지 않는 조회 명령(hostname·pwd·qstat·apstat·which 등)은 명령 기록으로 본다. */
(function (global) {
  'use strict';
  const H = global.HPCTraining = global.HPCTraining || {};
  const HOME = '/home/user01', S = '/scratch/user01', C = S + '/case01', SHARED = '/data/shared/datasets/iris_large', OUT = S + '/iris_out';
  const file = (e, p) => e.files[p];
  const ran = (e, re, ok) => e.log.some(x => re.test(x.line) && (!ok || x.exit === 0));
  const edited = (e, p, re) => e.edits.some(x => x.path === p && (x.tool === 'nano' || x.tool === 'vi') && re.test(x.text));
  const archive = (e, p) => e.meta[p]?.kind === 'archive' ? e.meta[p] : null;
  const top = e => e.cluster.jobs.filter(j => !j.parent);
  const aprunOk = (e, f) => (e.aprunLog || []).some(a => !a.code && f(a));
  const superfarm = e => e.shells.some(s => (s.modules || []).includes('superfarm'));
  const png = (e, p) => e.meta[p]?.kind === 'png';
  const procAlive = (e, pid) => e.procs.some(p => p.pid === pid && p.state !== 'killed' && (e.virtual < p.end || p.state === 'T'));
  // 2장 2.3 검색·파이프용 로그(하위 폴더). ERROR 줄 2개.
  const LOG = '[2026-11-20 09:00:01] INFO  Start simulation case01\n[2026-11-20 09:00:05] INFO  Step 1/5 mesh loaded\n[2026-11-20 09:03:12] INFO  Step 2/5 solver initialized\n[2026-11-20 09:07:40] WARN  residual not decreasing\n[2026-11-20 09:07:41] ERROR Solver diverged at iteration 152\n[2026-11-20 09:08:02] INFO  Step 3/5 restart from checkpoint\n[2026-11-20 09:15:30] INFO  Step 4/5 time step 0.01\n[2026-11-20 09:22:10] ERROR Output directory not writable: /scratch/user01/old\n[2026-11-20 09:22:11] INFO  Step 5/5 writing results\n[2026-11-20 09:25:00] INFO  Finished with 2 errors\n';
  const HYBRID_LAB = '#!/bin/bash\n#PBS -N hybrid_lab\n#PBS -q normal\n#PBS -l select=2:ncpus=64:mpiprocs=2:ompthreads=32 # 2노드, 노드당 2 MPI × 32 스레드\n#PBS -l walltime=04:00:00\n\ncd $PBS_O_WORKDIR\nexport OMP_NUM_THREADS=32\n# (과제) 빈칸을 채웁니다: 전체 MPI 수, 노드당 MPI 수, 소켓당 MPI 수, MPI당 스레드 수\naprun -n __ -N __ -S __ -d __ -cc depth ./my_hybrid_app\n';
  const LONG_SIM = '#!/bin/bash\n#PBS -N long_sim\n#PBS -q long\n#PBS -l select=16:ncpus=64\n#PBS -l walltime=72:00:00\n\ncd $PBS_O_WORKDIR\naprun -n 1024 -N 64 ./long_sim\n';
  const WAIT_SIM = '#!/bin/bash\n#PBS -N wait_sim\n#PBS -q normal\n#PBS -l select=64:ncpus=64\n#PBS -l walltime=12:00:00\n\ncd $PBS_O_WORKDIR\naprun -n 4096 -N 64 ./my_mpi_app\n';
  const MISSIONS = [
    { id: 'M2-1', track: 'ch2', section: 'M2-1 · 2장', title: '접속·경로',
      goal: '지금 있는 노드와 위치를 확인한 뒤 개인 스크래치 폴더(/scratch/user01)로 이동합니다.',
      hint: 'hostname → pwd → cd /scratch/user01 → pwd',
      steps: [
        { id: 'hostname', label: 'hostname 으로 노드 이름 확인', test: e => ran(e, /^hostname\b/, true) },
        { id: 'pwd', label: 'pwd 로 지금 위치 확인', test: e => ran(e, /(^|&&\s*|;\s*)pwd\b/, true) },
        { id: 'cd', label: '현재 작업 디렉터리가 /scratch/user01', test: e => e.shells.some(s => s.connection === 'connected' && s.cwd === S) }] },
    { id: 'M2-2', track: 'ch2', section: 'M2-2 · 2장', title: '파일·권한',
      goal: '중첩 폴더(/scratch/user01/project/bin)를 만들고 홈의 run.sh를 복사해 run_case.sh로 이름을 바꾼 뒤 실행 권한을 줍니다.',
      hint: 'mkdir -p /scratch/user01/project/bin → cp ~/run.sh /scratch/user01/project/bin/ → cd /scratch/user01/project/bin → mv run.sh run_case.sh → chmod +x run_case.sh → ls -lh',
      steps: [
        { id: 'mkdir', label: 'mkdir -p 로 project/bin 만들기', test: e => e.dirs.has(S + '/project/bin') },
        { id: 'copy', label: 'cp 로 복사, mv 로 run_case.sh 로 이름 바꾸기(원본은 홈에 그대로)', test: e => (S + '/project/bin/run_case.sh') in e.files && !((S + '/project/bin/run.sh') in e.files) && (HOME + '/run.sh') in e.files && file(e, S + '/project/bin/run_case.sh') === file(e, HOME + '/run.sh') },
        { id: 'chmod', label: '권한이 -rwxr-xr-x 로 바뀜', test: e => (S + '/project/bin/run_case.sh') in e.files && e.perms(S + '/project/bin/run_case.sh') === '-rwxr-xr-x' },
        { id: 'ls', label: 'ls -lh 로 권한·크기 확인', test: e => ran(e, /^ls\s+(-\w*l\w*\s*)+/, true) }] },
    { id: 'M2-3', track: 'ch2', section: 'M2-3 · 2장', title: '검색·파이프',
      goal: '하위 폴더(/scratch/user01/logs)에서 로그 파일을 찾고 끝부분을 본 뒤, ERROR 줄만 걸러 /scratch/user01/errors.txt 로 저장합니다.',
      hint: 'cd /scratch/user01 → find ./logs -name "*.log" → tail -n 5 logs/2026-11/case01/sim.log → grep -n "ERROR" logs/2026-11/case01/sim.log > errors.txt → cat errors.txt',
      start: e => { for (const d of [S + '/logs', S + '/logs/2026-11', S + '/logs/2026-11/case01', S + '/logs/2026-11/case02']) e.dirs.add(d); e.put(S + '/logs/2026-11/case01/sim.log', LOG); e.put(S + '/logs/2026-11/case02/notes.txt', 'case02: 아직 실행 전\n'); },
      steps: [
        { id: 'find', label: 'find 로 *.log 찾기', test: e => ran(e, /^find\s+.*-name\s+["']?\*\.log/, true) },
        { id: 'tail', label: 'tail -n 으로 끝부분 보기', test: e => ran(e, /^tail\s+(-n\s*\d+|-\d+)\b/, true) },
        { id: 'errors', label: 'errors.txt 에 ERROR 줄만(2줄) 저장', test: e => { const t = file(e, S + '/errors.txt'); if (!t) return false; const ls = t.split('\n').filter(Boolean); return ls.length === 2 && ls.every(l => /ERROR/.test(l)); } }] },
    { id: 'M2-4', track: 'ch2', section: 'M2-4 · 2장', title: '프로세스',
      goal: '노드의 가용 메모리를 확인하고, 명령을 백그라운드로 돌려 작업 번호를 본 뒤, 다른 세션에서 폭주 중인 내 프로세스(runaway_loop.py)의 PID를 찾아 끝냅니다.',
      hint: 'free -h → sleep 300 & → jobs → fg %1 대신 bg %1 → ps -u user01 -f → kill <runaway_loop.py의 PID> (안 끝나면 kill -9)',
      start: e => { e.runawayPid = e.spawnPreset({ pid: 3121, cmd: 'python3 runaway_loop.py', cpu: 99.8, mem: 12.4, rss: 33554432, age: 5400 }); },
      steps: [
        { id: 'free', label: 'free -h 로 가용 메모리 확인', test: e => ran(e, /^free\b.*-h/, true) },
        { id: 'bg', label: '& 로 백그라운드 실행 후 jobs', test: e => e.log.some(x => x.bgPid) && ran(e, /^jobs\b/) },
        { id: 'ps', label: 'ps -u user01 -f 로 PID 찾기', test: e => ran(e, /^ps\s+.*-u\s*user01/) || ran(e, /^ps\s+(aux|-ef)/) },
        { id: 'kill', label: '폭주 프로세스가 프로세스 표에서 사라짐', test: e => !!e.runawayPid && !procAlive(e, e.runawayPid) }] },
    { id: 'M2-5', track: 'ch2', section: 'M2-5 · 2장', title: '압축·모듈',
      goal: '결과 폴더(/scratch/user01/results)를 gzip 묶음으로 만들고, 쓸 수 있는 모듈과 지금 불러온 모듈을 봅니다.',
      hint: 'cd /scratch/user01 → tar -czvf results.tar.gz ./results/ → module avail → module list',
      steps: [
        { id: 'tar', label: '.tar.gz 파일 만들기', test: e => Object.keys(e.meta).some(p => /\.tar\.gz$|\.tgz$/.test(p) && archive(e, p)) },
        { id: 'avail', label: 'module avail 로 모듈 목록 보기', test: e => !!e.flags.moduleAvail },
        { id: 'list', label: 'module list 로 불러온 모듈 보기', test: e => !!e.flags.moduleList }] },
    { id: 'M3-1', track: 'ch3', section: 'M3-1 · 3장', title: 'PBS 제출',
      goal: '큐 정책을 조회한 뒤 기본 PBS 스크립트(job_basic.pbs)를 제출해 발급된 작업 ID를 확인합니다.',
      hint: 'cd /scratch/user01/case01 → qstat -q → cat job_basic.pbs → qsub job_basic.pbs → qstat -u user01 (작업이 끝나면 프로그램 출력은 run.log 에 있습니다. 스크립트가 aprun … > run.log 로 돌렸기 때문에 sim_case01.out·sim_case01.err 는 빈 파일로 생깁니다)',
      steps: [
        { id: 'queues', label: 'qstat -q 로 큐 정책 보기', test: e => ran(e, /^qstat\b.*-q\b/, true) },
        { id: 'submit', label: 'qsub job_basic.pbs 로 작업 ID 받기(큐에 Q 로 등록)', test: e => (e.submits || []).some(x => /job_basic\.pbs$/.test(x.script)) }] },
    { id: 'M3-2', track: 'ch3', section: 'M3-2 · 3장', title: 'ALPS 배치',
      goal: '노드당 64코어 기준 하이브리드(2노드 × 노드당 2 MPI × 32 스레드) 작업의 aprun 빈칸을 채워 제출하고, 요청 자원과 배치가 맞는지 확인합니다.',
      hint: 'cd /scratch/user01/case01 → nano job_hybrid_lab.pbs (aprun -n 4 -N 2 -S 1 -d 32 -cc depth) → qsub job_hybrid_lab.pbs → sim-wait 10 → apstat -u user01 → cat hybrid_lab.o*',
      start: e => { e.put(C + '/job_hybrid_lab.pbs', HYBRID_LAB); },
      steps: [
        { id: 'edit', label: '편집기로 aprun 빈칸 채우기', test: e => e.edits.some(x => x.path === C + '/job_hybrid_lab.pbs' && !/__/.test(x.text.split('\n').filter(l => /^\s*aprun\b/.test(l)).join('\n'))) },
        { id: 'placement', label: 'aprun -n 4 -N 2 -S 1 -d 32 로 요청 자원과 정확히 일치', test: e => aprunOk(e, a => a.pes === 4 && a.perNode === 2 && a.perSocket === 1 && a.depth === 32) }] },
    { id: 'M3-3', track: 'ch3', section: 'M3-3 · 3장', title: '상태·취소',
      goal: '이미 제출해 둔 두 작업(long_sim 실행 중, wait_sim 대기 중)의 PBS·ALPS 상태를 보고, 필요 없는 대기 작업(wait_sim)만 취소합니다.',
      hint: 'qstat -u user01 → apstat -u user01 → qdel <wait_sim 작업 ID> → qstat -u user01',
      start: async e => { const ep = e.epoch; await e.ensureBash(); if (e.epoch !== ep) return; const sub = (name, text) => { const r = e.cluster.submit({ user: 'user01', home: HOME, workdir: C, scriptName: name, scriptText: text, argv: [name], env: e.baseEnv('login01'), host: 'login01', isDir: q => e.dirs.has(q) }); e.put(C + '/' + name, text); return r.job; }; e.makeBinary(C + '/long_sim', 'long_sim', []); const a = sub('long_sim.pbs', LONG_SIM); const b = sub('wait_sim.pbs', WAIT_SIM); e.presetJobs = { run: a.seq, wait: b.seq }; if (e.epoch === ep) await e.advance(60); },
      steps: [
        { id: 'qstat', label: 'qstat -u user01 로 작업 상태 보기', test: e => ran(e, /^qstat\b.*-u\s*user01/, true) },
        { id: 'apstat', label: 'apstat -u user01 로 계산 노드 배치 보기', test: e => ran(e, /^apstat\b/, true) },
        { id: 'qdel', label: '대기 작업(wait_sim)만 큐에서 지움', test: e => { const p = e.presetJobs; if (!p) return false; const w = top(e).find(j => j.seq === p.wait), r = top(e).find(j => j.seq === p.run); return !!w && w.deleted && !!r && !r.deleted; },
          // 0.16.8: long_sim 을 지웠거나, wait_sim 이 지워지지 않은 채 끝났으면 이 단계는 더 통과할 수 없다 → hint 가 초기화를 안내한다.
          dead: e => { const p = e.presetJobs; if (!p) return false; const w = top(e).find(j => j.seq === p.wait), r = top(e).find(j => j.seq === p.run); return !r || !w || !!r.deleted || (w.state === 'F' && !w.deleted); },
          deadText: '유지해야 할 작업(long_sim)이 취소되었거나 대기 작업(wait_sim)이 이미 종료되었습니다. 왼쪽 목록에서 M3-3 미션을 다시 선택하면 초기화됩니다.' }] },
    { id: 'M3-4', track: 'ch3', section: 'M3-4 · 3장', title: '대화형·배열',
      goal: '디버깅용 대화형 세션을 받아 프롬프트가 바뀌는 것을 보고 나온 뒤, 작업 배열(#PBS -J 1-5)을 제출해 하위 작업 5개를 만듭니다.',
      hint: 'qsub -I -q debug -l select=1:ncpus=64 -l walltime=00:20:00 → hostname → exit → cd /scratch/user01/case01 → qsub job_array.pbs → qstat -t (제출 직후에는 Q, 하위 작업이 시작되면 배열 부모는 B·하위 작업은 R 로 바뀝니다. sim-wait 1 뒤 다시 qstat -t)',
      steps: [
        { id: 'interactive', label: 'qsub -I 로 대화형 프롬프트 전환', test: e => !!e.flags.interactive },
        { id: 'array', label: 'qsub job_array.pbs 로 하위 작업 5개 생성', test: e => top(e).some(j => j.array && j.subjobs.length === 5) }] },
    { id: 'M4-1', track: 'ch4', section: 'M4-1 · 4장', title: 'superfarm·CSV',
      goal: 'superfarm 모듈을 불러와 Python·R 경로를 확인하고, 50GB급 공용 저장소의 iris_part_01.csv를 cat 대신 head로 안전하게 확인합니다. (ls -lh 의 10G는 큰 자료를 다루는 상황을 보여 주는 표시 크기이고, 연습용 실제 내용은 파티션마다 150줄입니다.)',
      hint: 'module use ~/modulefiles → module load superfarm → which python3 Rscript → ls -lh /data/shared/datasets/iris_large/ → head -n 4 /data/shared/datasets/iris_large/iris_part_01.csv',
      steps: [
        { id: 'load', label: 'module use ~/modulefiles 후 module load superfarm', test: e => superfarm(e) },
        { id: 'which', label: 'which python3 Rscript 로 superfarm 경로 확인', test: e => { const w = (e.flags.which || []).filter(x => x.superfarm); return ['python3', 'Rscript'].every(n => w.some(x => x.names.includes(n) && x.out.includes('/opt/envs/superfarm/bin/' + n))); } },
        { id: 'head', label: 'head -n 4 로 헤더만 확인(cat 금지)', test: e => ran(e, /^head\s+(-n\s*4|-4)\s+\S*iris_part_0\d\.csv/, true) }] },
    { id: 'M4-2', track: 'ch4', section: 'M4-2 · 4장', title: 'Python·R 실행',
      goal: '공용 저장소의 분할 CSV를 Python(iris_analysis.py)과 R(iris_analysis.R)로 분석해, 스크래치(/scratch/user01/iris_out)에 PNG 그래프 2종을 남기고, 요약(품종별 평균·Test Accuracy)은 화면 출력으로 확인합니다.',
      hint: 'qsub -I -q debug -l select=1:ncpus=8 -l walltime=00:30:00 → cd ~/iris_lab → module use ~/modulefiles → module load superfarm → python3 iris_analysis.py → Rscript iris_analysis.R /data/shared/datasets/iris_large/iris_part_01.csv /scratch/user01/iris_out → ls -lh /scratch/user01/iris_out/ → exit',
      steps: [
        { id: 'py', label: 'python3 iris_analysis.py → iris_py_scatter.png', test: e => png(e, OUT + '/iris_py_scatter.png') },
        { id: 'r', label: 'Rscript iris_analysis.R → iris_r_scatter.png', test: e => png(e, OUT + '/iris_r_scatter.png') },
        { id: 'acc', label: 'Python·R 모두 Test Accuracy 출력', test: e => ['python', 'r'].every(l => (e.liveLog || []).some(x => x.lang === l && x.exit === 0 && /Test Accuracy:/.test(x.stdout))) }] },
    { id: 'M4-3', track: 'ch4', section: 'M4-3 · 4장', title: '분석 배치',
      goal: '홈으로 복사하지 않고 공용 저장소를 직접 읽는 job_iris.pbs(IRIS_DATA·OUT_DIR, 작업 배열 1-5)를 제출해 파티션별 결과를 만듭니다.',
      hint: 'cd ~/iris_lab → cat job_iris.pbs → qsub job_iris.pbs → qstat -t → sim-wait 10 → ls -lh /scratch/user01/iris_out/part_01/ → cat /scratch/user01/iris_out/part_01/py_result.txt',
      steps: [
        { id: 'array', label: '작업 배열 iris_py_r 5개 모두 성공', test: e => top(e).some(j => j.array && j.name === 'iris_py_r' && j.state === 'F' && j.subjobs.length === 5 && j.subjobs.every(s => s.exit === 0)) },
        { id: 'parts', label: 'part_01~05 마다 그 파티션을 읽은 py_result.txt·r_result.txt·PNG', test: e => [1, 2, 3, 4, 5].every(k => ['py', 'r'].every(l => { const t = file(e, OUT + '/part_0' + k + '/' + l + '_result.txt') || ''; return /Test Accuracy/.test(t) && t.includes('iris_part_0' + k + '.csv') && png(e, OUT + '/part_0' + k + '/iris_' + l + '_scatter.png'); })) },
        { id: 'ls', label: 'ls -lh 로 part_01 결과 확인', test: e => ran(e, /^ls\s+.*iris_out\/part_01/, true) }] },
  ];
  MISSIONS.forEach(m => { m.checks = m.steps.map(s => s.id); m.labels = Object.fromEntries(m.steps.map(s => [s.id, s.label])); m.test = true; });
  /* 0.16.7: 단계별 힌트(터미널의 hint 명령이 「아직 안 된 첫 단계」 하나만 보여 준다). 미션 전체 힌트(hint)는 그대로 둔다. */
  const STEP_HINTS = {
    'M2-1': { hostname: 'hostname', pwd: 'pwd', cd: 'cd /scratch/user01  (옮긴 뒤 pwd 로 확인)' },
    'M2-2': { mkdir: 'mkdir -p /scratch/user01/project/bin', copy: 'cp ~/run.sh /scratch/user01/project/bin/ → cd /scratch/user01/project/bin → mv run.sh run_case.sh', chmod: 'chmod +x run_case.sh  (project/bin 폴더 안에서)', ls: 'ls -lh' },
    'M2-3': { find: 'cd /scratch/user01 → find ./logs -name "*.log"', tail: 'tail -n 5 logs/2026-11/case01/sim.log', errors: 'grep -n "ERROR" logs/2026-11/case01/sim.log > errors.txt  (/scratch/user01 에서, 그다음 cat errors.txt)' },
    'M2-4': { free: 'free -h', bg: 'sleep 300 &  → jobs', ps: 'ps -u user01 -f  (runaway_loop.py 줄의 PID 를 봅니다)', kill: 'kill <runaway_loop.py 의 PID>  (안 끝나면 kill -9 <PID>, 다시 ps -u user01 -f 로 확인)' },
    'M2-5': { tar: 'cd /scratch/user01 → tar -czvf results.tar.gz ./results/', avail: 'module avail', list: 'module list' },
    'M3-1': { queues: 'qstat -q', submit: 'cd /scratch/user01/case01 → cat job_basic.pbs → qsub job_basic.pbs  (그다음 qstat -u user01)' },
    'M3-2': { edit: 'cd /scratch/user01/case01 → nano job_hybrid_lab.pbs  (aprun 줄의 빈칸 __ 을 채우고 Ctrl+O 저장, Ctrl+X 닫기)', placement: 'aprun 줄의 빈칸을 aprun -n 4 -N 2 -S 1 -d 32 -cc depth ./my_hybrid_app 로 채워 저장한 뒤 qsub job_hybrid_lab.pbs → sim-wait 10 → apstat -u user01 → cat hybrid_lab.o*' },
    'M3-3': { qstat: 'qstat -u user01', apstat: 'apstat -u user01', qdel: 'qdel <wait_sim 의 작업 번호>  (qstat -u user01 에서 S 칸이 Q 인 줄의 번호. long_sim 은 지우지 않습니다)' },
    'M3-4': { interactive: 'qsub -I -q debug -l select=1:ncpus=64 -l walltime=00:20:00 → hostname → exit', array: 'cd /scratch/user01/case01 → qsub job_array.pbs → qstat -t  (sim-wait 1 뒤 다시 qstat -t)' },
    'M4-1': { load: 'module use ~/modulefiles → module load superfarm', which: 'which python3 Rscript', head: 'ls -lh /data/shared/datasets/iris_large/ → head -n 4 /data/shared/datasets/iris_large/iris_part_01.csv  (cat 은 쓰지 않습니다)' },
    'M4-2': { py: 'qsub -I -q debug -l select=1:ncpus=8 -l walltime=00:30:00 → cd ~/iris_lab → module use ~/modulefiles → module load superfarm → python3 iris_analysis.py', r: 'Rscript iris_analysis.R /data/shared/datasets/iris_large/iris_part_01.csv /scratch/user01/iris_out  (대화형 작업 안, superfarm 을 불러온 상태에서)', acc: 'python3 iris_analysis.py 와 Rscript iris_analysis.R … 를 끝까지 실행하면 출력에 Test Accuracy 줄이 나옵니다(둘 다 나와야 완료). 결과 그림은 ls -lh /scratch/user01/iris_out/ 로 확인합니다.' },
    'M4-3': { array: 'cd ~/iris_lab → cat job_iris.pbs → qsub job_iris.pbs → qstat -t → sim-wait 10', parts: 'sim-wait 10 으로 하위 작업 5개가 끝나길 기다린 뒤 qstat -x -u user01  (결과는 /scratch/user01/iris_out/part_01 ~ part_05)', ls: 'ls -lh /scratch/user01/iris_out/part_01/  → cat /scratch/user01/iris_out/part_01/py_result.txt' },
  };
  MISSIONS.forEach(m => m.steps.forEach(s => { s.hint = (STEP_HINTS[m.id] || {})[s.id] || ''; }));
  /* 0.16.9(사용자 결정 A안): 단계별 「막힌 곳」 진단. 지금 상태·바로 전 명령을 보고, 그 단계가 왜 아직 안 끝났는지 한 줄로 알린다.
     hint 가 「막힌 곳:」으로 보여 준다. 해당 없으면 빈 글자. 미션 판정(test)은 건드리지 않는다. */
  const lastRun = (e, re) => { for (let i = e.log.length - 1; i >= 0; i--) if (re.test(e.log[i].line)) return e.log[i]; return null; };
  const NO_MODULE_USE = 'superfarm 은 개인 모듈 경로에 있습니다. module use ~/modulefiles 를 먼저 실행한 뒤 module load superfarm 을 합니다.';
  const NOT_LOADED = '아직 superfarm 을 불러오지 않아 python3 는 시스템 것이고 Rscript 는 없습니다. 먼저 모듈을 불러옵니다.';
  const STEP_WHY = {
    'M2-2': {
      mkdir: e => { const x = lastRun(e, /^mkdir\b/); return x && x.exit !== 0 && !/\s-\w*p/.test(x.line) ? 'mkdir 에 -p 가 없어 중간 폴더(project)를 만들지 못했습니다. mkdir -p 로 한 번에 만듭니다.' : ''; },
      copy: e => !((HOME + '/run.sh') in e.files) ? '홈의 원본 run.sh 가 없어졌습니다(mv 로 옮긴 듯합니다). 원본은 두고 cp 로 복사해야 합니다 — 왼쪽 목록에서 M2-2 미션을 다시 선택하면 초기화됩니다.' : (S + '/project/bin/run.sh') in e.files && !((S + '/project/bin/run_case.sh') in e.files) ? '복사는 됐습니다. 이제 project/bin 안에서 mv run.sh run_case.sh 로 이름을 바꿉니다.' : '',
      chmod: e => (HOME + '/run.sh') in e.files && e.perms(HOME + '/run.sh') !== '-rw-r--r--' ? '홈의 원본(~/run.sh) 권한이 바뀌었습니다. 실행 권한을 줄 파일은 /scratch/user01/project/bin/run_case.sh 입니다(원본은 chmod 644 ~/run.sh 로 되돌립니다).' : '' },
    'M2-3': {
      errors: e => { const t = file(e, S + '/errors.txt'), x = lastRun(e, /^grep\b/);
        if (t === undefined) return !x ? '' : x.exit !== 0 ? 'grep 이 찾은 줄이 없습니다. 패턴은 대문자 "ERROR", 대상은 logs/2026-11/case01/sim.log 입니다.' : !/>/.test(x.line) ? 'grep 결과를 화면에만 냈습니다. 끝에 > errors.txt 를 붙여 파일로 저장합니다(/scratch/user01 에서).' : 'errors.txt 가 /scratch/user01 에 없습니다. cd /scratch/user01 뒤에 다시 저장합니다.';
        return 'errors.txt 는 있지만 ERROR 줄 2개가 아닙니다(지금 ' + t.split('\n').filter(Boolean).length + '줄). 패턴 "ERROR", 대상 logs/2026-11/case01/sim.log 로 다시 저장합니다.'; } },
    'M2-4': { kill: e => lastRun(e, /^(kill|pkill)\b/) ? '방금 kill 한 것은 폭주 프로세스가 아니거나, 신호를 받고도 끝나지 않았습니다. ps -u user01 -f 에서 runaway_loop.py 줄의 PID 를 확인하고, 안 끝나면 kill -9 <PID> 를 씁니다.' : '' },
    'M3-2': {
      edit: e => { const n = ((file(e, C + '/job_hybrid_lab.pbs') || '').split('\n').filter(l => /^\s*aprun\b/.test(l)).join('\n').match(/__/g) || []).length; return n && e.edits.some(x => x.path === C + '/job_hybrid_lab.pbs') ? 'aprun 줄에 빈칸(__)이 ' + n + '개 남아 있습니다. -n -N -S -d 네 곳을 모두 채웁니다.' : ''; },
      placement: e => { const l = (file(e, C + '/job_hybrid_lab.pbs') || '').split('\n').find(x => /^\s*aprun\b/.test(x)) || ''; if (/__/.test(l)) return '';
        const want = { n: [4, '전체 MPI 수(2노드 × 2)'], N: [2, '노드당 MPI 수'], S: [1, '소켓당 MPI 수'], d: [32, 'MPI당 스레드 수'] }, bad = Object.keys(want).filter(k => { const m = new RegExp('\\s-' + k + '\\s*(\\d+)').exec(l); return !m || Number(m[1]) !== want[k][0]; });
        return bad.length ? 'aprun 값이 요청 자원(2노드 × 노드당 2 MPI × 32 스레드)과 다릅니다: ' + bad.map(k => '-' + k + ' 는 ' + want[k][0] + '(' + want[k][1] + ')').join(', ') + '. 고친 뒤 다시 qsub 합니다.' : ''; } },
    'M3-4': { array: e => e.activeShell && e.activeShell.job ? '지금은 대화형 작업 셸(계산 노드) 안입니다. 먼저 exit 로 로그인 노드에 돌아온 뒤 진행합니다.' : '' },
    'M4-1': { load: e => { const x = lastRun(e, /^module\s+(load|add)\s+.*superfarm/); return x && x.exit !== 0 ? NO_MODULE_USE : lastRun(e, /^(which\s+.*(python3|Rscript)|python3|Rscript)\b/) ? NOT_LOADED : ''; } },
  };
  MISSIONS.forEach(m => m.steps.forEach(s => { const w = (STEP_WHY[m.id] || {})[s.id]; if (w) s.why = w; }));
  H.CLI_MISSIONS = MISSIONS;
})(typeof window !== 'undefined' ? window : globalThis);
