"""호스팅에 올릴 묶음(.tar.gz)을 만든다. 저장소에는 아무것도 쓰지 않는다.

쓰는 법(저장소 맨 위에서):  python tools/make_bundle.py <묶음을 둘 폴더(저장소 밖)>

- 들어가는 것: app/ 폴더의 내용(맨 위 폴더 없이 — 풀면 그대로 호스팅의 앱 폴더가 된다)과 requirements.txt.
  호스팅의 설치 도구는 요구 목록을 앱 폴더 안에서 찾으므로 requirements.txt를 묶음의 맨 위에 넣는다.
- 빠지는 것: media/, private/, C:/(옛 흔적), __pycache__, *.pyc, 그리고 호스팅이 스스로 쓰는 passenger_wsgi.py.
  비밀값 파일(.env, hpc-portal.env)은 app/ 안에 없지만 이름으로도 한 번 더 막는다.
- 운영 실행에 쓰지 않는 파일도 뺀다(2026-11-29). 저장소에는 그대로 두고 묶음에만 넣지 않는다:
  시험(tests/·testdata/ 폴더, test_*.py·tests.py·tests_*.py·testsupport.py), 시연 시드(content/seed/, content/seed.py,
  qna/seed.py, hpc_seed_demo.py), 번역 원본(locale/*.po — 컴파일한 .mo는 넣는다), 출처 메모(PROVENANCE.md, naas/SOURCE.md).
  라이선스 고지(LICENSE.md·*-LICENSES.md)는 넣는다. 파일 무결성 점검(core/integrity.py)의 건너뛰기 목록에는 넣지 않는다 —
  서버에 이 파일들이 다시 생기면 「목록에 없는 파일」로 잡힌다. 서버에 남은 옛 사본은 처음 한 번 지운다(docs/h/배치-절차.md 7절).
- 자체 정적 파일(*/static/ 아래 .js·.css, vendor/ 폴더 제외)은 주석을 떼고(공백도 줄여) 넣는다(P025, 2026-11-26).
  저장소 원본의 설계 메모는 그대로 두고 방문자에게 내려가는 파일에만 주석이 없게 한다. rjsmin·rcssmin이 필요하다(내 PC에만,
  `pip install rjsmin rcssmin`). 라이선스 고지(/*! … */, 또는 license·copyright가 든 주석)는 남긴다.
  그래서 서버의 정적 원본은 git 사본과 글자가 다르다. 반영 전 확인은 이 묶음을 기준으로 한다.
- 끝나면 파일 수·크기·sha256을 낸다(올린 뒤 서버에서 같은 값인지 견준다).
- 묶음 옆에 hpc-portal-manifest.json(파일별 sha256 목록)도 쓴다(P031). 서버의 파일 무결성 점검(hpc_fim --install-manifest)과
  내 PC의 백업 대조(tools/verify_bundle.py)가 이 목록을 기준으로 쓴다. 판마다 내 PC에 보관한다.
"""
import hashlib
import io
import json
import re
import subprocess
import sys
import tarfile
import time
from pathlib import Path

import rcssmin
import rjsmin

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"
SKIP_TOP = {"media", "private", "C:", "tmp", "public"}
SKIP_NAMES = {"__pycache__", "passenger_wsgi.py", ".env", "hpc-portal.env", ".htaccess"}


# 운영 실행에 쓰지 않는 것(2026-11-29): 시험·시연 시드·번역 원본·출처 메모
DEV_DIRS = {"tests", "testdata"}
DEV_FILES = {"tests.py", "testsupport.py", "hpc_seed_demo.py", "PROVENANCE.md"}
DEV_PATHS = {("content", "seed"), ("content", "seed.py"), ("qna", "seed.py"), ("core", "static", "theme", "naas", "SOURCE.md")}


def runtime(rel):
    """운영에서 쓰는 파일인가(시험·시드·개발 메모가 아닌가)."""
    name = rel.parts[-1]
    if set(rel.parts[:-1]) & DEV_DIRS or name in DEV_FILES or rel.suffix == ".po":
        return False
    if name.endswith(".py") and (name.startswith("test_") or name.startswith("tests_")):
        return False
    return not any(rel.parts[:len(p)] == p for p in DEV_PATHS)


def wanted(path):
    rel = path.relative_to(APP)
    return (rel.parts[0] not in SKIP_TOP and not (set(rel.parts) & SKIP_NAMES) and path.suffix != ".pyc"
            and runtime(rel))


_COMMENT = re.compile(r"/\*.*?\*/", re.S)


def stripped(path):
    """자체 정적 .js·.css면 주석을 뗀 바이트, 아니면 None."""
    rel = path.relative_to(APP).parts
    if path.suffix not in (".js", ".css") or "static" not in rel or "vendor" in rel:
        return None
    text = path.read_text(encoding="utf-8")
    keep = [c for c in _COMMENT.findall(text) if not c.startswith("/*!") and re.search(r"license|copyright", c, re.I)]
    body = (rjsmin.jsmin(text, keep_bang_comments=True) if path.suffix == ".js"
            else rcssmin.cssmin(text, keep_bang_comments=True))
    return ("".join(c + "\n" for c in keep) + body + "\n").encode("utf-8")


def main():
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    out_dir = Path(sys.argv[1]).resolve()
    if ROOT == out_dir or ROOT in out_dir.parents:
        raise SystemExit("묶음은 저장소 밖 폴더에 만든다.")
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / "hpc-portal-app.tar.gz"
    files = sorted(p for p in APP.rglob("*") if p.is_file() and wanted(p))
    if any(p.is_symlink() for p in files):
        raise SystemExit("링크 파일이 있다(호스팅 도구가 거절한다).")
    listing = {}   # 묶음에 넣은 바이트의 sha256(파일 무결성 점검의 기준, P031). 서버에 풀린 파일과 글자까지 같다
    with tarfile.open(out, "w:gz") as archive:
        slim = 0
        for path in files:
            data = stripped(path)
            listing[path.relative_to(APP).as_posix()] = hashlib.sha256(path.read_bytes() if data is None else data).hexdigest()
            if data is None:
                archive.add(path, arcname=path.relative_to(APP).as_posix(), recursive=False)
                continue
            info = archive.gettarinfo(path, arcname=path.relative_to(APP).as_posix())
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
            slim += 1
        archive.add(ROOT / "requirements.txt", arcname="requirements.txt", recursive=False)
        listing["requirements.txt"] = hashlib.sha256((ROOT / "requirements.txt").read_bytes()).hexdigest()
    digest = hashlib.sha256(out.read_bytes()).hexdigest()
    try:
        commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, timeout=20).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        commit = ""
    manifest = out_dir / "hpc-portal-manifest.json"
    manifest.write_text(json.dumps({"bundle_sha256": digest, "commit": commit, "made": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                                    "files": listing}, ensure_ascii=False, indent=0, sort_keys=True), encoding="utf-8")
    print(f"목록 {manifest}")
    print(f"{out}\n파일 {len(files) + 1}개(주석 뗀 정적 파일 {slim}개) · {out.stat().st_size / 1e6:.1f}MB · sha256 {digest}")


if __name__ == "__main__":
    main()
