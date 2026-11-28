// T026: 사용 모의의 Python 진짜 실행 작업자(Web Worker, type: module). 사용 모의 화면(live-run.js)만 이 작업자를 만든다.
// 0.15.0·0.16.0: 사용 모의의 `module load superfarm` 뒤 python3. 환경 변수(PBS_*·ALPS_APP_PE 등)를 받고, 표준 출력·오류를 나누고,
// time.sleep은 실제로 쉬지 않고 가상 시간(초)으로 세어 돌려준다(작업 가상 시간에 더함).
// 런타임(Pyodide)은 같은 사이트의 런타임 묶음 경로에서 불러온다. 패키지를 다 불러온 뒤에는 이 작업자의 네트워크·저장소 전역을 지운다
// (계산 노드는 인터넷이 안 됨 F28, 학습자 파일은 탭 메모리에만 F40). 실행마다 새 프로세스처럼: 전역·경고 기록·그림·사용자 모듈을 비운다.
let py = null, roots = [], outBytes = 0, out = [], err = [], cut = false;
const LIMIT = 100000; // 화면에 돌려줄 출력 상한(글자 수 근사)
const HELPER = `
import sys, os, builtins, traceback, warnings
_hpc_filters = list(warnings.filters)
_hpc_environ = dict(os.environ)
import time as _hpc_time
_hpc_slept = [0.0]
def _hpc_sleep(sec):
    _hpc_slept[0] += max(0.0, float(sec))
_hpc_time.sleep = _hpc_sleep
def _hpc_run(path, argv, cwd, roots, env=None):
    # 새 프로세스처럼: 환경 변수·matplotlib 설정·pandas 옵션·그림·경고 기록·사용자 모듈을 처음 상태로
    _hpc_slept[0] = 0.0
    os.environ.clear(); os.environ.update(_hpc_environ)
    if env:
        os.environ.update({str(k): str(v) for k, v in dict(env).items()})
    try:
        import matplotlib
        matplotlib.rcdefaults()
        matplotlib.use('Agg')
        import matplotlib.pyplot as _plt
        _plt.close('all')
    except Exception:
        pass
    if 'pandas' in sys.modules:
        try:
            with warnings.catch_warnings():
                warnings.simplefilter('ignore')
                sys.modules['pandas'].reset_option('all')
        except Exception:
            pass
    for _m in list(sys.modules.values()):
        _r = getattr(_m, '__warningregistry__', None)
        if isinstance(_r, dict):
            _r.clear()
    warnings.filters[:] = _hpc_filters
    # 런타임 묶음(matplotlib 3.10 + Pillow) 안쪽에서 나는 판 경고는 학습자 코드와 무관해 숨긴다.
    warnings.filterwarnings('ignore', message='The [xy] parameter as float was deprecated')
    warnings._filters_mutated() if hasattr(warnings, '_filters_mutated') else None
    for _name, _m in list(sys.modules.items()):
        _f = getattr(_m, '__file__', None) or ''
        if any(_f == r or _f.startswith(r + '/') for r in roots):
            del sys.modules[_name]
    os.chdir(cwd)
    sys.argv = [path] + list(argv)
    sys.path[:] = [p for p in sys.path if not any(p == r or p.startswith(r + '/') for r in roots)]
    sys.path.insert(0, os.path.dirname(path))
    g = {'__name__': '__main__', '__file__': path, '__builtins__': builtins}
    try:
        with open(path, encoding='utf-8') as _fh:
            _src = _fh.read()
        _code = compile(_src, path, 'exec')
    except SyntaxError as e:
        traceback.print_exception(type(e), e, None)
        return 1
    except OSError as e:
        print("python3: can't open file '%s': [Errno %d] %s" % (path, e.errno or 2, e.strerror or 'No such file or directory'), file=sys.stderr)
        return 2
    try:
        exec(_code, g)
        return 0
    except SystemExit as e:
        c = e.code
        if c is None:
            return 0
        if isinstance(c, int):
            return c & 255
        print(c, file=sys.stderr)
        return 1
    except BaseException as e:
        traceback.print_exception(type(e), e, e.__traceback__.tb_next if e.__traceback__ else None)
        return 1
    finally:
        try:
            sys.stdout.flush(); sys.stderr.flush()
        except Exception:
            pass
`;
const dec = new TextDecoder();
function sink(list) {
  const d = new TextDecoder();
  return buf => {
    if (cut) return buf.length;
    const t = d.decode(buf, { stream: true });
    if (outBytes + t.length > LIMIT) { list.push(t.slice(0, Math.max(0, LIMIT - outBytes))); cut = true; outBytes = LIMIT; }
    else { list.push(t); outBytes += t.length; }
    return buf.length;
  };
}
function cutNetwork() {
  // 할 수 있는 만큼 막는다(best effort): 작업자 전역의 네트워크·저장소·하위 작업자. 동적 import()는 지울 수 없다.
  for (const k of ['fetch', 'XMLHttpRequest', 'WebSocket', 'EventSource', 'importScripts', 'indexedDB', 'caches', 'BroadcastChannel', 'WebTransport', 'Worker', 'SharedWorker']) {
    try { Object.defineProperty(self, k, { value: undefined, configurable: false, writable: false }); } catch (_) { try { self[k] = undefined; } catch (__) {} }
  }
  try { Object.defineProperty(self.navigator, 'storage', { value: undefined, configurable: false }); } catch (_) {}
}
function rmTree(fs, p) {
  let st; try { st = fs.lstat(p); } catch (_) { return; }
  if (fs.isDir(st.mode)) { for (const n of fs.readdir(p)) if (n !== '.' && n !== '..') rmTree(fs, p + '/' + n); fs.rmdir(p); } else fs.unlink(p);
}
function walk(fs, p, list) {
  let st; try { st = fs.lstat(p); } catch (_) { return; }
  if (fs.isDir(st.mode)) { for (const n of fs.readdir(p)) if (n !== '.' && n !== '..' && n !== '__pycache__') walk(fs, p + '/' + n, list); }
  else if (fs.isFile(st.mode)) list.push({ path: p, size: st.size });
}
self.onmessage = async e => {
  const m = e.data || {};
  try {
    if (m.type === 'init') {
      const { loadPyodide } = await import(m.base + 'pyodide/pyodide.mjs');
      py = await loadPyodide({ indexURL: m.base + 'pyodide/', stdin: () => null });
      await py.loadPackage(m.packages || [], { messageCallback: () => {}, errorCallback: () => {} });
      py.runPython(HELPER);
      cutNetwork();
      py.setStdout({ write: sink(out) }); py.setStderr({ write: sink(err) });
      self.postMessage({ type: 'ready', python: py.runPython('import sys; sys.version.split()[0]') });
      return;
    }
    if (m.type === 'run') {
      const fs = py.FS;
      roots = m.roots;
      fs.chdir('/'); // 지난 실행의 현재 폴더 안에 있으면 지울 수 없다
      for (const r of roots) rmTree(fs, r);
      const before = new Map();
      for (const [p, text] of Object.entries(m.files)) {
        const dir = p.slice(0, p.lastIndexOf('/')) || '/';
        fs.mkdirTree(dir); fs.writeFile(p, text); before.set(p, text);
      }
      for (const r of [...roots, ...(m.dirs || [])]) fs.mkdirTree(r);
      fs.mkdirTree(m.cwd);
      out.length = 0; err.length = 0; outBytes = 0; cut = false;
      const run = py.globals.get('_hpc_run');
      const argv = py.toPy(m.argv || []), rs = py.toPy(roots), envPy = py.toPy(m.env || {});
      let exit;
      try { exit = run(m.path, argv, m.cwd, rs, envPy); } finally { argv.destroy(); rs.destroy(); envPy.destroy(); run.destroy(); }
      const slept = py.runPython('_hpc_slept[0]');
      // 바뀌거나 새로 생긴 파일만 돌려준다(20개·2MB까지).
      const list = []; for (const r of roots) walk(fs, r, list);
      const files = [], seen = new Set();
      for (const f of list) {
        if (seen.has(f.path) || files.length >= 20) continue; seen.add(f.path);
        if (f.size > 2097152) continue;
        const data = fs.readFile(f.path);
        const old = before.get(f.path);
        let text = null; try { text = new TextDecoder('utf-8', { fatal: true }).decode(data); if (/\u0000/.test(text)) text = null; } catch (_) { text = null; }
        if (text !== null && old === text) continue;
        if (text !== null) files.push({ path: f.path, text });
        else files.push({ path: f.path, kind: /\.png$/i.test(f.path) && data[0] === 0x89 && data[1] === 0x50 ? 'png' : 'data', data, bytes: data.length });
      }
      self.postMessage({ type: 'done', id: m.id, output: out.join(''), stderr: err.join(''), slept, truncated: cut, exit, files }, files.filter(f => f.data).map(f => f.data.buffer));
    }
  } catch (err) {
    self.postMessage({ type: 'error', id: m.id, message: String(err && err.message || err).slice(-2000) });
  }
};
