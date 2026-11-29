"""app/training/ 의 자산을 고친 뒤 app/training/data/manifest.json 의 파일 해시와 판 번호를 맞춘다.

2026-11-25부터 이 저장소가 사용 교육·사용 모의의 원본이다(P015). 자산을 고치면 브라우저가 새 파일을 받도록 판 번호를 올린다
(주소의 ?ver= 에 붙는다).

  python tools/training_manifest.py            해시만 다시 적는다
  python tools/training_manifest.py 0.16.5     판 번호도 바꾼다(스크립트·스타일의 ver 가운데 옛 판 번호인 것)
"""
import hashlib
import json
import re
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
BASE = Path(__file__).resolve().parents[1] / "app" / "training"
ROOTS = {"static": BASE / "static" / "training", "data": BASE / "data" / "plugin", "pages": BASE / "pages"}


def main():
    path = BASE / "data" / "manifest.json"
    info = json.loads(path.read_text(encoding="utf-8"))
    if len(sys.argv) > 1:
        new, old = sys.argv[1], info["version"]
        if not re.fullmatch(r"\d+\.\d+\.\d+", new):
            sys.exit("판 번호는 1.2.3 꼴")
        for group in ("styles", "scripts"):
            for entry in info[group]:
                if entry.get("ver") == old:
                    entry["ver"] = new
        info["version"] = new
    changed = 0
    for group, root in ROOTS.items():
        files = {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(root.rglob("*")) if p.is_file()}
        changed += sum(1 for k, v in files.items() if info["files"][group].get(k) != v) + len(set(info["files"][group]) - set(files))
        info["files"][group] = files
    path.write_text(json.dumps(info, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(f"판 {info['version']} · 바뀐 파일 {changed}개")


if __name__ == "__main__":
    main()
