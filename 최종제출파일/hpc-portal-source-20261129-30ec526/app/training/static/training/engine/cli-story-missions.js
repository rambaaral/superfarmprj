/* 사용 모의 0.16.0(D043) — 코스 B · 통합 스토리 실전 코스(7단계). 설계서 「신규 연구원 user01의 첫 슈퍼컴퓨터 Iris 분석 리포트 제출」.
   단계는 이어진다: 앞 단계를 마치고 「다음 단계」로 가면 상태(폴더·정리한 프로세스·고친 PBS 파일·결과물)를 그대로 가지고 간다(enter만 실행).
   새로고침·다른 단계로 바로 가기처럼 처음부터 들어오면, 앞 단계들의 표준 풀이 명령을 다시 실행해 같은 상태를 만든다(start = replay).
   돌발 상황 2종: 2단계 로그인 노드 폭주 프로세스(heavy_iris_load.py), 4단계 일부러 틀린 job_iris.pbs(module load 빠짐·aprun -d 16). */
(function (global) {
  'use strict';
  const H = global.HPCTraining = global.HPCTraining || {};
  const HOME = '/home/user01', S = '/scratch/user01', P = S + '/iris_project', OUT = S + '/iris_out', SHARED = '/data/shared/datasets/iris_large';
  const ran = (e, re, ok) => e.log.some(x => re.test(x.line) && (!ok || x.exit === 0));
  const edited = (e, p, f) => e.edits.some(x => x.path === p && (x.tool === 'nano' || x.tool === 'vi') && f(x.text));
  const top = e => e.cluster.jobs.filter(j => !j.parent);
  const irisJobs = e => top(e).filter(j => j.array && j.workdir === P);
  const readFileOf = (e, re) => e.log.some(x => /^(cat|less|more|tail|head)\b/.test(x.line) && re.test(x.line) && x.exit === 0);
  const alive = (e, pid) => e.procs.some(p => p.pid === pid && p.state !== 'killed' && (e.virtual < p.end || p.state === 'T'));
  const fixedJob = () => (H.IRIS && H.IRIS.files['job_iris.pbs']) || '';
  const spawnHeavy = e => { if (!e.heavyPid || !e.procs.some(p => p.pid === e.heavyPid)) e.heavyPid = e.spawnPreset({ pid: 4417, cmd: 'python3 heavy_iris_load.py', cpu: 99.0, mem: 25.4, rss: 67108864, age: 2700 }); };
  // 단계별 표준 풀이(처음부터 들어올 때 앞 단계 상태를 만드는 데 쓴다)
  const REPLAY = {
    B1: ['ls -lh ' + SHARED + '/', 'head -n 4 ' + SHARED + '/iris_part_01.csv', 'mkdir -p ' + P + ' ' + OUT],
    B2: ['ps -u user01 -f', 'pkill -f heavy_iris_load.py'],
    B3: ['module use ~/modulefiles && module load superfarm', 'which python3 Rscript', 'cp ~/templates/* ' + P + '/'],
    B4: ['cd ' + P, 'qsub job_iris.pbs', 'sim-wait 3', 'qstat -u user01', 'cat iris_job.err.1'],
    B5: [e => { e.put(P + '/job_iris.pbs', fixedJob()); }, 'cd ' + P, 'qsub job_iris.pbs', 'qstat -u user01', 'sim-wait 1', 'apstat -u user01', 'sim-wait 10'],
    B6: ['cd ' + P, 'grep "Test Accuracy" ' + OUT + '/part_*/*_result.txt', 'tar -czvf iris_results.tar.gz -C ' + OUT + ' .'],
  };
  const ORDER = ['B1', 'B2', 'B3', 'B4', 'B5', 'B6', 'B7'];
  const ENTER = { B2: e => spawnHeavy(e) };
  // 처음부터 들어올 때: 앞 단계 풀이를 조용히 다시 실행하고, 이 단계에 들어가는 사건(enter)을 일으킨다.
  const startAt = id => async e => {
    const k = ORDER.indexOf(id); if (k <= 0) return;
    const ep = e.epoch; await e.ensureBash(); if (e.epoch !== ep) return;
    for (const prev of ORDER.slice(0, k)) {
      if (ENTER[prev]) ENTER[prev](e);
      for (const step of REPLAY[prev] || []) { if (e.epoch !== ep) return; if (typeof step === 'function') step(e); else await e.run(step, e.activeShell, true); }
    }
    if (e.epoch !== ep) return; // 그사이 다른 미션·방식으로 옮김: 새 상태를 건드리지 않는다
    if (ENTER[id]) ENTER[id](e);
    // 다시 실행한 앞 단계 명령은 이 단계의 판정에 쓰지 않는다(기록 표시).
    markOld(e); e.replayedTo = id;
  };
  const markOld = e => { e.log.forEach(x => { x.replayed = true; }); e.edits.forEach(x => { x.replayed = true; }); (e.submits || []).forEach(x => { x.replayed = true; }); e.flags.apstatLive = 0; e.flags.which = []; };
  const live = e => e.log.filter(x => !x.replayed);
  const ranNow = (e, re, ok) => live(e).some(x => re.test(x.line) && (!ok || x.exit === 0));
  const editedNow = (e, p, f) => e.edits.some(x => !x.replayed && x.path === p && (x.tool === 'nano' || x.tool === 'vi') && f(x.text));
  const STAGES = [
    { id: 'B1', section: 'STAGE 01', title: '접속 및 공용 데이터 확인',
      message: '공용 저장소의 50GB급 분할 데이터셋을 복사하지 말고 헤더만 확인하세요.',
      goal: '로그인 노드(login01)에서 ls -lh 로 파티션별 용량(각 10GB)을 확인하고, cat·cp 대신 head 로 스키마만 본 뒤 스크래치에 프로젝트·출력 폴더를 만듭니다.',
      hint: 'ls -lh /data/shared/datasets/iris_large/ → head -n 4 /data/shared/datasets/iris_large/iris_part_01.csv → mkdir -p /scratch/user01/iris_project /scratch/user01/iris_out',
      steps: [
        { id: 'ls', label: 'ls -lh 로 파티션 용량(10G) 확인', test: e => live(e).some(x => /^ls\s+(-\w*l\w*\s*)+/.test(x.line) && x.exit === 0 && (/iris_large/.test(x.line) || x.cwd === SHARED)) },
        { id: 'head', label: 'head -n 4 로 헤더만 확인', test: e => ranNow(e, /^head\s+(-n\s*4|-4)\s+\S*iris_part_0\d\.csv/, true) },
        { id: 'mkdir', label: 'iris_project·iris_out 폴더 만들기', test: e => e.dirs.has(P) && e.dirs.has(OUT) }] },
    { id: 'B2', section: 'STAGE 02', title: '돌발 상황 1 — 로그인 노드 과부하',
      message: '로그인 노드가 느려졌습니다! 잘못 실행된 내 프로세스를 찾아 종료하세요.',
      banner: '시스템 경고: login01 부하가 높습니다. user01 의 프로세스가 CPU 99%·메모리 64GB를 쓰고 있습니다. 로그인 노드에서 대용량 처리를 하는 프로세스를 정리하세요.',
      goal: '누군가 50GB 데이터를 로그인 노드에서 직접 읽으려 띄워 둔 python3 heavy_iris_load.py 를 ps 로 찾아 PID로 끝냅니다.',
      hint: 'ps -u user01 -f (또는 top) → kill <heavy_iris_load.py 의 PID> (안 끝나면 kill -9 <PID>) → ps -u user01 -f',
      start: startAt('B2'), enter: e => spawnHeavy(e),
      steps: [
        { id: 'ps', label: 'ps -u user01 -f 로 폭주 프로세스 찾기', test: e => ranNow(e, /^ps\s+.*-u\s*user01/) || ranNow(e, /^ps\s+(aux|-ef)/) || ranNow(e, /^top\b/) },
        { id: 'kill', label: 'heavy_iris_load.py 가 프로세스 표에서 사라짐', test: e => !!e.heavyPid && !alive(e, e.heavyPid) }] },
    { id: 'B3', section: 'STAGE 03', title: 'superfarm 환경 로드 및 분석 코드 준비',
      message: 'superfarm 모듈을 불러와 Python·R 경로를 검증하고 스크립트를 가져오세요.',
      goal: '개인화 모듈 경로를 추가해 superfarm 을 로드하고, 홈의 템플릿(~/templates)을 스크래치 작업 폴더(iris_project)로 복사합니다.',
      hint: 'module use ~/modulefiles && module load superfarm → which python3 Rscript → cp ~/templates/* /scratch/user01/iris_project/ → ls /scratch/user01/iris_project',
      start: startAt('B3'),
      steps: [
        { id: 'load', label: 'module use ~/modulefiles → module load superfarm', test: e => e.shells.some(s => (s.modules || []).includes('superfarm')) },
        { id: 'which', label: 'which python3 Rscript 로 경로 검증', test: e => { const w = (e.flags.which || []).filter(x => x.superfarm); return ['python3', 'Rscript'].every(n => w.some(x => x.names.includes(n))); } },
        { id: 'copy', label: '템플릿 3개를 iris_project 로 복사', test: e => ['iris_analysis.py', 'iris_analysis.R', 'job_iris.pbs'].every(n => (P + '/' + n) in e.files) }] },
    { id: 'B4', section: 'STAGE 04', title: '돌발 상황 2 — 1차 배치 실패 및 에러 로그 진단',
      message: '제출한 작업이 3초 만에 종료됐습니다. 에러 로그를 열어 원인을 찾으세요.',
      goal: '준비된 job_iris.pbs 를 그대로 제출해 실패를 확인하고, iris_job.err 로그에서 원인(aprun: Claim exceeds reservation … · 모듈 미로드)을 직접 읽습니다.',
      hint: 'cd /scratch/user01/iris_project → qsub job_iris.pbs → qstat -u user01 → sim-wait 2 → ls → cat iris_job.err.1 (작업 배열이라 하위 작업 번호가 붙음)',
      start: startAt('B4'),
      steps: [
        { id: 'submit', label: 'job_iris.pbs 제출', test: e => (e.submits || []).some(x => x.script === P + '/job_iris.pbs' && !x.replayed) || irisJobs(e).length > 0 },
        { id: 'failed', label: '작업이 실패로 끝남(Exit_status ≠ 0)', test: e => irisJobs(e).some(j => j.state === 'F' && j.subjobs.some(s => s.exit !== 0)) },
        { id: 'diagnose', label: 'iris_job.err 로그 읽기', test: e => live(e).some(x => /^(cat|less|more|tail|head)\b/.test(x.line) && /iris_job\.err/.test(x.line) && x.exit === 0) }] },
    { id: 'B5', section: 'STAGE 05', title: '스크립트 수정, 재제출 및 실행 모니터링',
      message: '스크립트를 고쳐 다시 제출하고 계산 노드에 정상 배치되었는지 확인하세요.',
      goal: '내장 편집기에서 module load superfarm 을 넣고 aprun -d 를 요청 자원(8코어)에 맞게 고쳐 다시 제출한 뒤, qstat·apstat 으로 계산 노드 배치를 확인합니다.',
      hint: 'nano job_iris.pbs (module use ~/modulefiles 아래에 module load superfarm, aprun -n 1 -d 8 로) → qsub job_iris.pbs → qstat -u user01 → sim-wait 1 → qstat -u user01 (R) → apstat -u user01 → sim-wait 10 → qstat -x -u user01',
      start: startAt('B5'),
      steps: [
        { id: 'edit', label: '편집기로 module load superfarm 추가·aprun -d 8 로 고치기', test: e => editedNow(e, P + '/job_iris.pbs', t => /^\s*module\s+(load|add)\s+(\S+\s+)*superfarm\b/m.test(t) && !/aprun[^\n]*-d\s*(9|[1-9]\d)/.test(t)) },
        { id: 'apstat', label: '실행 중(R)에 qstat·apstat 으로 계산 노드 배치 확인', test: e => !!e.flags.apstatLive && ranNow(e, /^qstat\b/, true) },
        { id: 'done', label: '다시 낸 작업 배열 5개 모두 성공', test: e => irisJobs(e).some(j => j.state === 'F' && j.subjobs.length === 5 && j.subjobs.every(s => s.exit === 0)) }] },
    { id: 'B6', section: 'STAGE 06', title: '결과 정확도 검증 및 아카이빙',
      message: 'Python과 R의 분류 정확도를 확인하고 결과 파일을 하나로 묶으세요.',
      goal: 'part_01~05 의 텍스트 결과에서 Test Accuracy 를 한 번에 뽑고, 모든 파티션의 결과와 PNG 이미지를 iris_results.tar.gz 로 묶습니다.',
      hint: 'cd /scratch/user01/iris_project → grep "Test Accuracy" /scratch/user01/iris_out/part_*/*_result.txt → tar -czvf iris_results.tar.gz -C /scratch/user01/iris_out . → tar -tzvf iris_results.tar.gz',
      start: startAt('B6'),
      steps: [
        { id: 'grep', label: 'grep 으로 Test Accuracy 일괄 추출', test: e => ranNow(e, /^grep\s+.*Test Accuracy.*part_/, true) },
        { id: 'tar', label: 'iris_results.tar.gz 에 결과·PNG 묶기', test: e => Object.entries(e.meta).some(([p, m]) => /iris_results\.tar\.gz$/.test(p) && m && m.kind === 'archive' && [1, 2, 3, 4, 5].every(k => [/\/py_result\.txt$/, /\/r_result\.txt$/, /\/[^/]+\.png$/].every(re => m.entries.some(x => x.rel.includes('part_0' + k + '/') && re.test(x.rel))))) }] },
    { id: 'B7', section: 'STAGE 07', title: '로컬 반출 및 세션 종료',
      message: '압축한 최종 리포트를 로컬 PC로 동기화하고 세션을 마무리하세요.',
      goal: '50GB 원본은 공용 저장소에 그대로 두고, 수백 KB로 요약·압축된 iris_results.tar.gz 만 내 PC로 내려받은 뒤 exit 로 세션을 마칩니다. 실제로는 내 PC에서 rsync -avz user01@hpc.example.ac.kr:/scratch/user01/iris_project/iris_results.tar.gz ./ 를 씁니다(이 연습장에서는 왼쪽 SFTP 칸의 내려받기로 대신).',
      hint: '왼쪽 SFTP 칸 경로에 /scratch/user01/iris_project → iris_results.tar.gz 고르기 → 내려받기 → 터미널에서 exit',
      start: startAt('B7'),
      steps: [
        { id: 'download', label: 'iris_results.tar.gz 내려받기(SFTP)', test: e => (e.flags.downloadedPaths || []).some(p => /iris_results\.tar\.gz$/.test(p)) },
        { id: 'exit', label: 'exit 로 세션 종료', test: e => e.shells.some(s => s.connection === 'closed') || live(e).some(x => /^(exit|logout)\b/.test(x.line) && !x.inJob) }] },
  ];
  STAGES.forEach((m, i) => { m.track = 'story'; m.order = i; m.checks = m.steps.map(s => s.id); m.labels = Object.fromEntries(m.steps.map(s => [s.id, s.label])); m.test = true; });
  /* 0.16.7: 단계별 힌트(터미널의 hint 명령용). */
  const STEP_HINTS = {
    B1: { ls: 'ls -lh /data/shared/datasets/iris_large/', head: 'head -n 4 /data/shared/datasets/iris_large/iris_part_01.csv  (cat·cp 는 쓰지 않습니다)', mkdir: 'mkdir -p /scratch/user01/iris_project /scratch/user01/iris_out' },
    B2: { ps: 'ps -u user01 -f  (또는 top — heavy_iris_load.py 줄의 PID 를 봅니다)', kill: 'kill <heavy_iris_load.py 의 PID>  (안 끝나면 kill -9 <PID>, 다시 ps -u user01 -f 로 확인)' },
    B3: { load: 'module use ~/modulefiles && module load superfarm', which: 'which python3 Rscript', copy: 'cp ~/templates/* /scratch/user01/iris_project/ → ls /scratch/user01/iris_project' },
    B4: { submit: 'cd /scratch/user01/iris_project → qsub job_iris.pbs', failed: 'qstat -u user01 → sim-wait 2 → qstat -x -u user01  (작업이 끝날 때까지 기다립니다)', diagnose: 'ls → cat iris_job.err.1  (작업 배열이라 하위 작업 번호가 붙습니다)' },
    B5: { edit: 'nano job_iris.pbs  (module use ~/modulefiles 아래에 module load superfarm 을 넣고, aprun 을 -n 1 -d 8 로 고친 뒤 Ctrl+O, Ctrl+X)', apstat: 'qsub job_iris.pbs → qstat -u user01 → sim-wait 1 → qstat -u user01 (R 인지) → apstat -u user01', done: 'sim-wait 10 → qstat -x -u user01  (하위 작업 5개가 모두 끝날 때까지)' },
    B6: { grep: 'grep "Test Accuracy" /scratch/user01/iris_out/part_*/*_result.txt', tar: 'cd /scratch/user01/iris_project → tar -czvf iris_results.tar.gz -C /scratch/user01/iris_out . → tar -tzvf iris_results.tar.gz' },
    B7: { download: '왼쪽 SFTP 칸의 경로에 /scratch/user01/iris_project → iris_results.tar.gz 고르기 → 내려받기', exit: 'exit' },
  };
  STAGES.forEach(m => m.steps.forEach(s => { s.hint = (STEP_HINTS[m.id] || {})[s.id] || ''; }));
  /* 0.16.9: 단계별 「막힌 곳」 진단(코스 A 와 같은 방식, 이 단계에 들어온 뒤의 명령만 본다). */
  const lastNow = (e, re) => { const l = live(e); for (let i = l.length - 1; i >= 0; i--) if (re.test(l[i].line)) return l[i]; return null; };
  const STEP_WHY = {
    B1: { mkdir: e => { const x = lastNow(e, /^mkdir\b/); return x && x.exit !== 0 ? 'mkdir 가 실패했습니다. 경로를 확인하고 mkdir -p /scratch/user01/iris_project /scratch/user01/iris_out 처럼 -p 를 붙입니다.' : e.dirs.has(P) !== e.dirs.has(OUT) ? '폴더가 하나만 만들어졌습니다. iris_project 와 iris_out 둘 다 필요합니다.' : ''; } },
    B2: { kill: e => lastNow(e, /^(kill|pkill)\b/) ? '방금 kill 한 것은 heavy_iris_load.py 가 아니거나, 신호를 받고도 끝나지 않았습니다. ps -u user01 -f 에서 PID 를 확인하고, 안 끝나면 kill -9 <PID> 를 씁니다.' : '' },
    B3: { load: e => { const x = lastNow(e, /^module\s+(load|add)\s+.*superfarm/); return x && x.exit !== 0 ? 'superfarm 은 개인 모듈 경로에 있습니다. module use ~/modulefiles 를 먼저 실행한 뒤 module load superfarm 을 합니다.' : lastNow(e, /^(which\s+.*(python3|Rscript)|python3|Rscript)\b/) ? '아직 superfarm 을 불러오지 않아 python3 는 시스템 것이고 Rscript 는 없습니다. 먼저 모듈을 불러옵니다.' : ''; } },
    B5: { edit: e => { const t = e.files[P + '/job_iris.pbs']; if (t === undefined || !e.edits.some(x => x.path === P + '/job_iris.pbs' && !x.replayed)) return '';
      const miss = []; if (!/^\s*module\s+(load|add)\s+(\S+\s+)*superfarm\b/m.test(t)) miss.push('module load superfarm 줄이 아직 없습니다(module use ~/modulefiles 아래에 넣습니다)'); if (/aprun[^\n]*-d\s*(9|[1-9]\d)/.test(t)) miss.push('aprun 의 -d 가 요청 자원(8코어)보다 큽니다(-d 8 로)');
      return miss.length ? 'job_iris.pbs 를 고쳤지만 ' + miss.join(', 그리고 ') + '.' : ''; } },
    B6: { tar: e => { const a = Object.entries(e.meta).find(([p, m]) => /iris_results\.tar\.gz$/.test(p) && m && m.kind === 'archive'); if (!a) return '';
      const miss = [1, 2, 3, 4, 5].filter(k => ![/\/py_result\.txt$/, /\/r_result\.txt$/, /\/[^/]+\.png$/].every(re => a[1].entries.some(x => x.rel.includes('part_0' + k + '/') && re.test(x.rel))));
      return miss.length ? 'iris_results.tar.gz 에 ' + miss.map(k => 'part_0' + k).join('·') + ' 의 결과(py_result.txt·r_result.txt·PNG)가 빠져 있습니다. 출력 폴더 전체를 묶습니다: tar -czvf iris_results.tar.gz -C /scratch/user01/iris_out .' : ''; } },
  };
  STAGES.forEach(m => m.steps.forEach(s => { const w = (STEP_WHY[m.id] || {})[s.id]; if (w) s.why = w; }));
  H.STORY_MISSIONS = STAGES;
  // 앞 단계를 마치고 다음 단계로 「이어서」 갈 때(초기화 없음).
  H.storyEnter = (e, id) => { const m = STAGES.find(x => x.id === id); e.mission = id; markOld(e); if (m && m.enter) m.enter(e); };
  H.STORY_REPLAY = REPLAY;
})(typeof window !== 'undefined' ? window : globalThis);
