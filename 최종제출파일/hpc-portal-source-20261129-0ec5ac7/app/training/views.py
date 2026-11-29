"""사용 교육(홈과 1–4장)과 사용 모의. 교육 플러그인(hpc-training)의 PHP가 하던 일을 옮겼다. 모두 이메일 확인을 마친 회원 전용이다(access.py, P010·P011).

- 사용 교육(includes/edu.php): 본문은 저장소 파일(pages/*.html, 운영 글 11·372–374·384의 반영본)을 글자 그대로 낸다.
  본문의 <!--hpc-edu-side--> … <!--/hpc-edu-side--> 구간(세부 목차·학습 목표·기준 상자)은 왼쪽 메뉴 아래(lnb_after)에 그리고 본문에서 뺀다.
- 사용 모의(includes/render.php hpc_training_sim, hpc-training.php의 자산 등록, includes/live.php): 브라우저 안에서만 도는 정적 자산이다.
  불러오는 순서와 대체 안내 HTML은 tools/sync_training.py가 PHP에서 뽑아 data/manifest.json에 적어 둔 것을 쓴다.
  서버가 하는 일은 설정값(JSON)을 페이지에 넣는 것뿐이다. 입력한 명령·파일은 서버로 오지 않는다.
"""
import json
import mimetypes
import re
from functools import lru_cache
from pathlib import Path

from django.conf import settings
from django.http import FileResponse, Http404
from django.shortcuts import render
from django.templatetags.static import static
from django.utils._os import safe_join
from django.utils.safestring import mark_safe
from django.views.decorators.csp import csp_override, csp_report_only_override

from core.csp import allow_inline_style
from django.views.decorators.http import require_safe

from accounts import keys
from core import pages

from .access import members_page

BASE = Path(__file__).resolve().parent
PAGES_DIR, DATA_DIR = BASE / "pages", BASE / "data"
EDU_KEYS = {"home": "usage-training", "ch1": "edu-ch1", "ch2": "edu-ch2", "ch3": "edu-ch3", "ch4": "edu-ch4"}
_BLOCK_COMMENT = re.compile(r"<!-- /?wp:[a-z]+(?: \{[^>]*\})? /?-->\n?")
_SIDE = re.compile(r"<!--hpc-edu-side-->(.*?)<!--/hpc-edu-side-->", re.S)
_SIDE_WITH_GAP = re.compile(r"<!--hpc-edu-side-->.*?<!--/hpc-edu-side-->\s*", re.S)
# 같은 사이트의 경로만(/로 시작, 영문·숫자·-_./). live.php hpc_training_live_clean_path
_RUNTIME_PATH = re.compile(r"^/[A-Za-z0-9._/-]+$")
# 처음 실행 때 불러 둘 패키지(live.php hpc_training_live_config의 $image. 0.16.0: 교재 4장 예제의 MASS lda)
LIVE_IMAGE = {"python": {"packages": ["pandas", "scikit-learn", "matplotlib"]}, "r": {"packages": ["MASS", "dplyr", "ggplot2"]}}


def manifest():
    return _manifest((DATA_DIR / "manifest.json").stat().st_mtime_ns)


@lru_cache(maxsize=2)
def _manifest(_stamp):
    return json.loads((DATA_DIR / "manifest.json").read_text(encoding="utf-8"))


def asset(path, version=None):
    return static("training/" + path) + (f"?ver={version}" if version else "")


def read_page(name):
    """페이지 본문 파일에서 워드프레스 블록 표시(<!-- wp:html --> 등)만 떼어 낸다. 그 밖의 글자는 그대로다."""
    return _BLOCK_COMMENT.sub("", (PAGES_DIR / name).read_text(encoding="utf-8"))


# ── 사용 교육 ──────────────────────────────────────────────────────────────

def edu_parts(key):
    """(왼쪽 메뉴 아래에 그릴 조각, 본문). 새 교육자료 본문(class="hpc-edu")이 아니면 옮기지 않는다."""
    content = read_page(key + ".html")
    side = _SIDE.search(content) if 'class="hpc-edu"' in content else None
    if not side or not side.group(1).strip():
        return "", content
    return side.group(1).strip(), _SIDE_WITH_GAP.sub("", content, count=1)


@require_safe
@members_page
def edu(request, key):
    page = pages.by_name(EDU_KEYS[key])
    side, body = edu_parts(key)
    version = manifest()["version"]
    return allow_inline_style(render(request, "training/edu.html", {  # 본문 파일(해시 고정)에 style 속성이 있다
        "page": page, "side": mark_safe(side), "body": mark_safe(body),
        "is_edu": 'class="hpc-edu"' in body,
        "edu_css": asset("edu/edu.css", version), "edu_js": asset("edu/edu.js", version),
        "body_class": _body_class(page),
    }))


def _body_class(page):
    """워드프레스가 페이지에 붙이던 body 클래스(상위·하위 표시 포함)."""
    names = ["page-template-default", "page", f"page-id-{page['id']}"]
    if pages.children(page):
        names.append("page-parent")
    if page.get("parent"):
        names += ["page-child", f"parent-pageid-{page['parent']}"]
    return " ".join(names) + " "


# ── 사용 모의 ──────────────────────────────────────────────────────────────

def runtime_url():
    """실제 실행 런타임 묶음의 주소(같은 사이트 경로, 끝은 /). 모양이 틀리면 빈 글자."""
    path = (settings.HPC_RUNTIME_URL or "").strip()
    if not path or not _RUNTIME_PATH.match(path) or ".." in path or "//" in path:
        return ""
    return path.rstrip("/") + "/"


def read_runtime_manifest(folder):
    """묶음 설명서(manifest.json)를 서버 파일에서 읽어 판·크기를 확인한다(live.php hpc_training_live_read_manifest).
    필요한 언어 항목이나 라이선스 안내 파일이 없으면 None."""
    try:
        file = Path(folder) / "manifest.json"
        if not file.is_file() or file.stat().st_size > 1048576:
            return None
        data = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("schema") != "hpc-training-runtime/1":
        return None
    notice = str(data.get("notice") or "")
    if not re.fullmatch(r"[A-Za-z0-9._-]+\.txt", notice) or not (Path(folder) / notice).is_file():
        return None
    out = {"notice": notice}
    for key in ("python", "r", "syntax"):
        entry = data.get(key)
        if not isinstance(entry, dict) or "bytes" not in entry or "runtime" not in entry:
            return None
        out[key] = {"bytes": int(entry["bytes"]), "runtime": str(entry["runtime"]).strip(),
                    "version": str(entry.get("python") or entry.get("r") or entry.get("c") or "").strip()}
        if int(entry.get("first_bytes") or 0) > 0:
            out[key]["first_bytes"] = int(entry["first_bytes"])
    return out


def live_config(request):
    """실제 실행 설정(live.php hpc_training_live_config). 꺼져 있거나 묶음 설명서를 못 읽으면 None."""
    path = runtime_url()
    if not settings.HPC_TRAINING_LIVE or not path or not settings.HPC_RUNTIME_DIR:
        return None
    info = read_runtime_manifest(settings.HPC_RUNTIME_DIR)
    if not info:
        return None
    return {"base": request.build_absolute_uri(path), "python": info["python"], "r": info["r"],
            "notice": request.build_absolute_uri(path + info["notice"]), "image": LIVE_IMAGE,
            "worker": request.build_absolute_uri(asset("runtime/"))}


def sim_config(request):
    """페이지 안 JSON(id=hpc-training-config)에 넣는 값. render.php hpc_training_sim의 $config와 같은 키·순서."""
    info = manifest()
    commands = DATA_DIR / "plugin/explain/commands.json"
    explain = {"commands": json.loads(commands.read_text(encoding="utf-8")), "scripts": {}} if commands.is_file() else None
    return {
        "explain": explain,
        "bash": {"bundle": request.build_absolute_uri(asset("vendor/just-bash.js", info["justbash_version"]))},
        "trainingUrl": request.build_absolute_uri(pages.by_name("usage-training")["url"]),
        "live": live_config(request),
        # 진도는 브라우저에 저장한다(서버에 두지 않음). 한 브라우저를 여러 계정이 쓰면 섞이므로 저장 키에 붙일 계정별 값을 준다
        # (QA 2026-11-26). 계정 번호가 드러나지 않게 HMAC 앞 16자만.
        "progress_key": keys.scoped_key("sim-progress", request.user.pk)[:16] if request.user.is_authenticated else "",
    }


def json_script(value):
    """<script type="application/json"> 안에 넣을 JSON(태그·따옴표·&를 \\u 표기로 바꿔 HTML을 깨지 않게)."""
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    for char in "<>&'":
        text = text.replace(char, "\\u%04x" % ord(char))
    return text.replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


@require_safe
@members_page
def simulation(request):
    page = pages.by_name("usage-simulation")
    info = manifest()
    before, _, after = read_page("sim.html").partition("[hpc_terminal_sim]")
    return allow_inline_style(render(request, "training/sim.html", {   # 사용 모의만 Pyodide·webR(WASM)를 돌린다(P031), xterm이 <style>을 넣는다
        "page": page, "before": mark_safe(before), "after": mark_safe(after),
        "sim_inner": mark_safe(info["sim_inner_html"]), "config": mark_safe(json_script(sim_config(request))),
        "test_hooks": settings.HPC_TRAINING_TEST_HOOKS,
        "styles": [asset(s["path"], s["ver"]) for s in info["styles"]],
        "scripts": [asset(s["path"], s["ver"]) for s in info["scripts"]],
        "body_class": _body_class(page),
    }), wasm=True)


@csp_override({})
@csp_report_only_override({})
@require_safe
def runtime_file(request, path):
    """로컬 개발(DEBUG) 전용: 런타임 묶음 폴더의 파일을 같은 사이트 경로로 내준다. 운영에서는 웹 서버가 직접 내준다(호스팅 관문 H).
    운영의 웹 서버는 이 파일들에 CSP를 붙이지 않으므로 여기서도 붙이지 않는다(작업자 스크립트는 자기 응답의 CSP를 따른다 —
    붙이면 webR 작업자가 로컬에서만 막힌다. 2026-11-25 확인)."""
    if not settings.DEBUG or not settings.HPC_RUNTIME_DIR:
        raise Http404
    try:
        file = Path(safe_join(settings.HPC_RUNTIME_DIR, path))
    except Exception:
        raise Http404
    if not file.is_file() or file.name.startswith("."):
        raise Http404
    kind = {".wasm": "application/wasm", ".mjs": "text/javascript", ".js": "text/javascript", ".json": "application/json",
            ".txt": "text/plain; charset=utf-8"}.get(file.suffix.lower()) or mimetypes.guess_type(file.name)[0] or "application/octet-stream"
    return FileResponse(file.open("rb"), content_type=kind)
