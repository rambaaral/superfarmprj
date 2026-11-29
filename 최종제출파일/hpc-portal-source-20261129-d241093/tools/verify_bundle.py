"""내 PC에 받아 둔 운영 백업의 코드 묶음(app.tar.gz)을 배치 목록(hpc-portal-manifest.json)과 견준다(P031).

쓰는 법:  python tools/verify_bundle.py <백업 폴더 또는 app.tar.gz> <목록 파일>

- 서버에 접속하지 않는다. tools/backup_live.ps1이 받은 app.tar.gz(서버 앱 폴더의 사본)와 그 판을 올릴 때 만든 목록을 견준다.
- 서버 쪽 점검(hpc_fim)은 같은 계정을 가진 침입자가 끌 수 있다. 이 대조는 서버 밖의 기준으로 하므로 그 경우에도 잡는다.
- 내는 것: 바뀐 파일·없어진 파일·목록에 없는 파일(경로만). 다르면 종료 코드 1.
- 배치 전에 돌린다: 다르면 반영을 멈춘다(덮어 풀면 증거가 사라진다).
- 서버에만 있는 파일(passenger_wsgi.py, stderr.log, tmp/, public/, .htaccess)과 __pycache__는 보지 않는다(app/core/integrity.py와 같은 규칙).
"""
import hashlib
import json
import sys
import tarfile
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
SKIP_TOP = {"media", "private", "C:", "tmp", "public"}
SKIP_NAMES = {"__pycache__", "passenger_wsgi.py", ".env", "hpc-portal.env", ".htaccess", "stderr.log"}


def compare(archive_path, manifest_path):
    expected = json.loads(Path(manifest_path).read_text(encoding="utf-8"))["files"]
    seen, out = set(), []
    with tarfile.open(archive_path, "r:gz") as archive:
        for member in archive:
            parts = member.name.split("/")
            if parts[0] == "app":
                parts = parts[1:]
            if not parts or not parts[0] or parts[0] in SKIP_TOP or set(parts) & SKIP_NAMES or parts[-1].endswith(".pyc"):
                continue
            rel = "/".join(parts)
            if member.issym() or member.islnk():
                out.append(("링크", rel))
                continue
            if not member.isfile():
                continue
            seen.add(rel)
            if rel not in expected:
                out.append(("목록에 없는 파일", rel))
            elif hashlib.sha256(archive.extractfile(member).read()).hexdigest() != expected[rel]:
                out.append(("내용이 바뀜", rel))
    out += [("없어짐", rel) for rel in sorted(expected) if rel not in seen]
    return len(seen), out


def main():
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    source = Path(sys.argv[1])
    archive = source / "app.tar.gz" if source.is_dir() else source
    count, found = compare(archive, sys.argv[2])
    for kind, rel in found:
        print(f"{kind} · {rel}")
    print(f"{archive} · 파일 {count}개 · 목록과 다른 것 {len(found)}건")
    raise SystemExit(1 if found else 0)


if __name__ == "__main__":
    main()
