"""파일 무결성 점검(P031 침입 탐지 1단계). root 없는 호스팅에서 예약 작업(hpc_hourly)과 관리 명령 hpc_fim이 쓴다.

무엇을 보나(내용은 어디에도 적지 않는다. 종류와 경로만):
- 앱 폴더(BASE_DIR): 배치 묶음의 파일별 sha256 목록(tools/make_bundle.py가 낸 hpc-portal-manifest.json)과 견줘
  바뀐 파일(changed)·없어진 파일(missing)·목록에 없는 파일(added).
- 공개 정적 폴더(STATIC_ROOT): 묶음의 `<앱>/static/<경로>`가 그대로 복사된 것이므로 같은 해시여야 한다(changed·missing).
- 공개 폴더(HPC_WEBROOT): 맨 위에 기준에 없던 항목(new-top), 실행될 수 있는 파일(exec-file — 이 사이트에는 PHP가 없다), .htaccess 해시.
- 계정의 지속 수단: crontab, ~/.ssh/authorized_keys, 셸 시작 파일의 해시.
- 비공개 폴더(HPC_PRIVATE_DIR): 맨 위의 새 항목, 링크, 실행 파일 모양의 이름(runtime/ 제외).
- (전체 점검만) 가상 환경 패키지: 각 배포판 RECORD의 sha256과 대조, RECORD에 없는 .pth·sitecustomize.

기준(목록·기준값)과 상태(해시 캐시)는 비공개 폴더의 integrity/에 둔다 — 앱 폴더 밖이라 묶음을 덮어 풀어도 남고 웹에서 닿지 않는다.
기준이 없으면(로컬·시험, 아직 설치 전) 아무것도 보지 않는다.

한계: 같은 계정을 가진 침입자는 이 점검과 기준을 함께 고칠 수 있다. 최종 대조는 서버 밖(내 PC의 백업을 tools/verify_bundle.py로)에서 한다.
"""
import base64
import csv
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sysconfig
from datetime import datetime, timedelta, timezone
from pathlib import Path

from django.conf import settings

# make_bundle.py가 묶음에서 빼는 것과 같아야 한다(서버에만 있는 파일). stderr.log는 호스팅의 앱 기록이다.
APP_SKIP_TOP = {"media", "private", "C:", "tmp", "public"}
APP_SKIP_NAMES = {"__pycache__", "passenger_wsgi.py", ".env", "hpc-portal.env", ".htaccess", "stderr.log"}
EXEC_NAME = re.compile(r"\.(php\d?|phtml|phar|cgi|pl|sh|asp|aspx|jsp)$|^\.user\.ini$|^php\.ini$", re.I)
PHP_HEAD = (b"<?php", b"<?=")
RUNTIME_TOP = "hpc-runtime"   # 사용 모의 런타임 묶음(크다): 이름만 본다
RC_FILES = (".ssh/authorized_keys", ".bashrc", ".bash_profile", ".profile")
FULL_EVERY = timedelta(hours=24)
KEEP_ITEMS = 60
SETTING_KEY = "fim_last"
KIND_LABELS = {
    "changed": "내용이 바뀜", "missing": "없어짐", "added": "목록에 없는 파일", "symlink": "링크", "new-top": "맨 위의 새 항목",
    "exec-file": "실행될 수 있는 파일", "htaccess-changed": ".htaccess가 바뀜", "htaccess-new": "새 .htaccess",
    "htaccess-missing": ".htaccess가 없어짐", "account-changed": "계정 설정이 바뀜", "pkg-changed": "패키지 파일이 바뀜",
    "pkg-missing": "패키지 파일이 없어짐", "pkg-unlisted": "패키지 목록에 없는 시작 파일",
}


def folder():
    path = Path(settings.HPC_PRIVATE_DIR) / "integrity"
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def _read(name, default):
    try:
        return json.loads((Path(settings.HPC_PRIVATE_DIR) / "integrity" / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _write(name, value):
    target = folder() / name
    temp = target.with_suffix(".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True), encoding="utf-8")
    os.chmod(temp, 0o600)
    os.replace(temp, target)


def manifest():
    data = _read("manifest.json", None)
    return data if isinstance(data, dict) and isinstance(data.get("files"), dict) else None


def sha256(path, chunk=1 << 20):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(chunk), b""):
            digest.update(block)
    return digest.hexdigest()


def _cached_sha(path, rel, cache, full):
    """크기·고친 때·상태 바뀐 때가 지난번과 같으면 지난 해시를 쓴다(전체 점검은 언제나 다시 읽는다)."""
    info = path.stat()
    meta = [info.st_size, info.st_mtime_ns, info.st_ctime_ns]
    old = cache.get(rel)
    if not full and isinstance(old, list) and old[:3] == meta:
        return old[3]
    digest = sha256(path)
    cache[rel] = meta + [digest]
    return digest


def app_files(base=None):
    base = Path(base or settings.BASE_DIR)
    for root, dirs, files in os.walk(base):
        rel_root = Path(root).relative_to(base)
        if rel_root.parts and rel_root.parts[0] in APP_SKIP_TOP:
            dirs[:] = []
            continue
        dirs[:] = [d for d in dirs if d not in APP_SKIP_NAMES and not (rel_root == Path(".") and d in APP_SKIP_TOP)]
        for name in files:
            if name in APP_SKIP_NAMES or name.endswith(".pyc"):
                continue
            yield (rel_root / name).as_posix(), Path(root) / name


def check_app(expected, cache, full=False, accepted=()):
    out, seen = [], set()
    for rel, path in app_files():
        seen.add(rel)
        if path.is_symlink():
            out.append(("symlink", "app/" + rel))
            continue
        if rel not in expected:
            if rel not in accepted:
                out.append(("added", "app/" + rel))
            continue
        if _cached_sha(path, "app/" + rel, cache, full) != expected[rel]:
            out.append(("changed", "app/" + rel))
    out += [("missing", "app/" + rel) for rel in sorted(expected) if rel not in seen]
    return out


def static_target(rel):
    """묶음의 `<…>/static/<경로>` → 공개 정적 폴더의 `<경로>`. 정적 파일이 아니면 None."""
    parts = rel.split("/")
    if "static" not in parts[:-1]:
        return None
    return "/".join(parts[parts.index("static") + 1:])


def check_static(expected, cache, full=False):
    root, out = Path(settings.STATIC_ROOT), []
    if not root.is_dir():
        return out
    for rel, digest in sorted(expected.items()):
        target = static_target(rel)
        if not target:
            continue
        path = root / target
        if not path.is_file():
            out.append(("missing", "static/" + target))
        elif _cached_sha(path, "static/" + target, cache, full) != digest:
            out.append(("changed", "static/" + target))
    return out


def _php_head(path):
    try:
        with open(path, "rb") as handle:
            return handle.read(64).lstrip().startswith(PHP_HEAD)
    except OSError:
        return False


def webroot():
    value = getattr(settings, "HPC_WEBROOT", "")
    return Path(value) if value and Path(value).is_dir() else None


def webroot_snapshot():
    """기준으로 찍어 둘 값: 맨 위 항목 이름과 .htaccess 해시."""
    root = webroot()
    if root is None:
        return {"top": [], "htaccess": {}}
    marks = {}
    for found in sorted(root.rglob(".htaccess")):
        if found.is_file() and not found.is_symlink():
            marks[found.relative_to(root).as_posix()] = sha256(found)
    return {"top": sorted(p.name for p in root.iterdir()), "htaccess": marks}


def check_webroot(baseline):
    root, out = webroot(), []
    if root is None:
        return out
    now = webroot_snapshot()
    out += [("new-top", "webroot/" + name) for name in now["top"] if name not in baseline.get("top", [])]
    old = baseline.get("htaccess", {})
    for rel, digest in now["htaccess"].items():
        if rel not in old:
            out.append(("htaccess-new", "webroot/" + rel))
        elif old[rel] != digest:
            out.append(("htaccess-changed", "webroot/" + rel))
    out += [("htaccess-missing", "webroot/" + rel) for rel in old if rel not in now["htaccess"]]
    for current, dirs, files in os.walk(root):
        rel_dir = Path(current).relative_to(root)
        in_runtime = bool(rel_dir.parts) and rel_dir.parts[0] == RUNTIME_TOP
        for name in files:
            path = Path(current) / name
            if EXEC_NAME.search(name) or (not in_runtime and _php_head(path)):
                out.append(("exec-file", "webroot/" + (rel_dir / name).as_posix()))
    return out


def account_snapshot():
    """crontab과 로그인 열쇠·셸 시작 파일의 해시(내용은 남기지 않는다). 없으면 빈 글자."""
    marks = {}
    try:
        listing = subprocess.run(["crontab", "-l"], capture_output=True, timeout=20)
        marks["crontab"] = hashlib.sha256(listing.stdout).hexdigest() if listing.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        marks["crontab"] = "error"
    home = Path.home()
    for rel in RC_FILES:
        path = home / rel
        try:
            marks[rel] = sha256(path) if path.is_file() else ""
        except OSError:
            marks[rel] = "error"
    return marks


def check_account(baseline):
    now = account_snapshot()
    return [("account-changed", name) for name, value in sorted(now.items()) if baseline.get(name, value) != value]


def private_snapshot():
    base = Path(settings.HPC_PRIVATE_DIR)
    return sorted(p.name for p in base.iterdir()) if base.is_dir() else []


def check_private(baseline):
    base, out = Path(settings.HPC_PRIVATE_DIR), []
    if not base.is_dir():
        return out
    known = set(baseline) | {"integrity"}
    out += [("new-top", "private/" + name) for name in private_snapshot() if name not in known and not name.endswith(".lock")]
    for current, dirs, files in os.walk(base):
        rel_dir = Path(current).relative_to(base)
        if rel_dir.parts and rel_dir.parts[0] == "runtime":
            dirs[:] = []
            continue
        for name in list(dirs) + files:
            path = Path(current) / name
            if path.is_symlink():
                out.append(("symlink", "private/" + (rel_dir / name).as_posix()))
        out += [("exec-file", "private/" + (rel_dir / name).as_posix()) for name in files if EXEC_NAME.search(name)]
    return out


def check_packages(site_packages=None):
    """설치된 패키지 파일이 설치 기록(RECORD)의 sha256과 같은지. RECORD에 없는 .pth·sitecustomize는 시작할 때 저절로 실행된다."""
    base, out, listed = Path(site_packages or sysconfig.get_paths()["purelib"]), [], set()
    if not base.is_dir():
        return out
    for record in sorted(base.glob("*.dist-info/RECORD")):
        try:
            with open(record, newline="", encoding="utf-8") as handle:
                rows = list(csv.reader(handle))
        except (OSError, csv.Error, UnicodeDecodeError):
            out.append(("pkg-changed", "packages/" + record.relative_to(base).as_posix()))
            continue
        for row in rows:
            if not row:
                continue
            listed.add(row[0])
            if len(row) < 2 or not row[1].startswith("sha256="):
                continue
            path = base / row[0]
            if not path.is_file():
                if not row[0].endswith(".pyc"):
                    out.append(("pkg-missing", "packages/" + row[0]))
                continue
            digest = base64.urlsafe_b64encode(bytes.fromhex(sha256(path))).rstrip(b"=").decode()
            if digest != row[1][7:]:
                out.append(("pkg-changed", "packages/" + row[0]))
    for path in sorted(base.iterdir()):
        if (path.suffix == ".pth" or path.name in ("sitecustomize.py", "usercustomize.py")) and path.name not in listed:
            out.append(("pkg-unlisted", "packages/" + path.name))
    return out


def _now():
    return datetime.now(timezone.utc)


def run(full=None, save=True):
    """점검 한 번. 기준이 없으면 {"state": "기준 없음"}. 돌려주는 값은 예약 작업 기록에 한 줄로 남는다(개수뿐)."""
    data = manifest()
    if data is None:
        return {"state": "기준 없음"}
    state = _read("state.json", {})
    cache, baseline = state.get("cache", {}), state.get("baseline", {})
    if full is None:   # 하루에 한 번은 모두 다시 읽는다
        try:
            full = _now() - datetime.fromisoformat(state.get("full_at", "")) > FULL_EVERY
        except (TypeError, ValueError):
            full = True
    found = check_app(data["files"], cache, full, accepted=set(baseline.get("accepted", [])))
    found += check_static(data["files"], cache, full)
    found += check_webroot(baseline.get("webroot", {}))
    found += check_account(baseline.get("account", {}))
    found += check_private(baseline.get("private", []))
    if full:
        found += [item for item in check_packages() if item[1] not in set(baseline.get("packages", []))]
        state["full_at"] = _now().isoformat()
    state["cache"] = {key: value for key, value in cache.items()}
    result = {"at": _now().isoformat(), "full": bool(full), "count": len(found), "items": [f"{kind}:{where}" for kind, where in found[:KEEP_ITEMS]],
              "manifest": str(data.get("bundle_sha256", ""))[:12], "commit": str(data.get("commit", ""))[:12]}
    if save:
        _write("state.json", state)
        from applications.models import Setting

        before = last()
        Setting.objects.update_or_create(key=SETTING_KEY, defaults={"value": result})
        if found and result["items"] != (before.get("items") or []):   # 새로 찾았거나 찾은 것이 달라졌을 때만 기록·경보
            from . import audit

            mark = hashlib.sha256("\n".join(result["items"]).encode()).hexdigest()[:12]
            audit.record("fim", severity="high", count=len(found), items=result["items"][:10], mark=mark)
    return result


def install(path, expect_sha="", accept_added=False):
    """배치 직후: 새 목록을 기준으로 삼는다. 앱 폴더가 목록과 다르면(바뀜·없어짐) 받지 않는다.

    목록에 없는 파일(added — 덮어 풀기는 옛 파일을 지우지 않는다)은 accept_added일 때만 「알고 있는 것」으로 적는다.
    돌려주는 값: (설치했는가, 찾은 것 목록).
    """
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("files"), dict):
        raise ValueError("목록 파일의 모양이 다릅니다.")
    if expect_sha and data.get("bundle_sha256") != expect_sha:
        raise ValueError("목록의 묶음 sha256이 기대한 값과 다릅니다.")
    found = check_app(data["files"], {}, full=True) + check_static(data["files"], {}, full=True)
    blocking = [item for item in found if item[0] != "added"]
    if blocking:
        return False, found
    added = [where[len("app/"):] for kind, where in found if kind == "added"]
    packages = [where for _kind, where in check_packages()]   # 설치 때 이미 어긋나 있는 패키지 파일(호스팅 도구가 고친 것 등)은 기준으로 적는다
    baseline = {"webroot": webroot_snapshot(), "account": account_snapshot(), "private": private_snapshot(),
                "accepted": added if accept_added else [], "packages": packages, "installed": _now().isoformat()}
    shutil.copyfile(path, folder() / "manifest.json.tmp")
    os.chmod(folder() / "manifest.json.tmp", 0o600)
    os.replace(folder() / "manifest.json.tmp", folder() / "manifest.json")
    _write("state.json", {"cache": {}, "baseline": baseline, "full_at": ""})
    return True, found


def last():
    from applications.models import Setting

    row = Setting.objects.filter(pk=SETTING_KEY).first()
    return row.value if row and isinstance(row.value, dict) else {}


NEW_WARNING = "파일 무결성 점검에서 기준과 다른 것이 {}건 있습니다(예: {}). 서버에서 「python manage.py hpc_fim --report」로 확인하세요."


def warnings():
    """관리 화면 경고. 마지막 점검이 찾은 것이 있을 때만."""
    result = last()
    if not result.get("count"):
        return []
    sample = ", ".join(str(item) for item in (result.get("items") or [])[:3])
    return [NEW_WARNING.format(result["count"], sample)]
