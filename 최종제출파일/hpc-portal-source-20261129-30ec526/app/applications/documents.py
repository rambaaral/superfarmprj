"""신청서 문서(HWPX·HWP·PDF). 지금 사이트 documents.php hpc_document()·runtime.php를 옮긴 것.

- 미리 만들지 않고 내려받기 요청 때 만든다. 지금 저장된 내용(data)으로 만든다(제출본이 아니다).
- 저장 위치: {비공개 폴더}/generated/{신청 번호}-{해시 앞 16자}-r11/application.{형식}. 같은 내용이면 다시 만들지 않는다.
- HWPX는 파이썬(hwpx.py)이 채우고, HWP·PDF는 RHWP 실행 파일이 바꾼다(90초 제한).
"""
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile

from django.conf import settings

from accounts.errors import Refused

from . import formtpl, hwpx, mapped, rules
from .rules import T
from .uploads import private_dir

try:  # 운영·시험 환경은 리눅스다. 윈도에서 모듈을 읽을 때만 잠금을 건너뛴다.
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None

FORMATS = ("hwpx", "hwp", "pdf")
CONVERT_SECONDS = 90
SUFFIX = "-r11"
# 저장소에 든 양식(플러그인 resources/application.hwpx와 같은 파일)의 지문. 다르면 문서를 만들지 않는다.
TEMPLATE_SHA = "d6aa445e660414e97cd9ede5faf09466a1a8d33b1bd997635b8d8ed47f799e27"
MSG_NO_TOOL = "이 서버에서는 문서 변환 도구를 실행할 수 없습니다. 호스팅의 프로세스 실행 권한을 확인해 주세요."
MSG_START_FAILED = "변환 도구 실행 실패"
MSG_CONVERT_FAILED = "문서 변환 실패 또는 시간 초과. 관리자에게 알려주세요."


def template_source():
    return str(getattr(settings, "HPC_TEMPLATE_SOURCE", ""))


def template_file():
    path = template_source()
    if not os.path.isfile(path):
        raise Refused("양식 파일 무결성 확인 실패")
    with open(path, "rb") as fh:
        if hashlib.sha256(fh.read()).hexdigest() != TEMPLATE_SHA:
            raise Refused("양식 파일 무결성 확인 실패")
    return path


def converter_config():
    return {"bin": settings.HPC_RHWP_BIN, "fonts": settings.HPC_FONT_DIR, "sans": settings.HPC_FONT_SANS,
            "serif": settings.HPC_FONT_SERIF, "mono": settings.HPC_FONT_MONO}


def fill(data, out_path, source=None, template=None):
    """template이 없거나 판 1(legacy)이면 옛 방식 그대로, 그 밖의 판은 그 판의 칸 좌표대로(mapped) 채운다."""
    try:
        if template is None or formtpl.is_legacy(template):
            hwpx.fill_hwpx(data, out_path, source or template_file())
        else:
            mapped.fill(data, out_path, source or formtpl.file_path(template), template.schema)
    except hwpx.TemplateError as exc:
        raise Refused(str(exc))


def convert(source, out, fmt, seconds=CONVERT_SECONDS):
    """RHWP로 HWP·PDF를 만든다. 셸을 거치지 않고 인자 목록으로만 실행한다."""
    cfg = converter_config()
    if not os.access(cfg["bin"], os.X_OK):
        raise Refused(MSG_NO_TOOL)
    folder = os.path.dirname(out)
    # 변환 도구가 출력 형식을 확장자로 정하므로 임시 파일도 같은 확장자를 쓴다(PHP 원본과 같음).
    temp = os.path.join(folder, "pending." + fmt)
    if fmt == "hwp":
        args = [cfg["bin"], "convert", source, temp]
    else:
        args = [cfg["bin"], "export-pdf", source, "-o", temp, "--font-path", cfg["fonts"], "--fallback-sans", cfg["sans"],
                "--fallback-serif", cfg["serif"], "--fallback-mono", cfg["mono"]]
    with open(os.path.join(folder, "convert.log"), "ab") as log:
        try:
            code = subprocess.run(args, stdin=subprocess.DEVNULL, stdout=log, stderr=log, timeout=seconds).returncode
        except subprocess.TimeoutExpired:
            code = -9  # 제한 시간에 프로세스를 죽인 뒤다
        except OSError:
            raise Refused(MSG_START_FAILED)
    if code != 0 or not os.path.isfile(temp) or os.path.getsize(temp) < 100:
        if os.path.isfile(temp):
            os.unlink(temp)
        raise Refused(MSG_CONVERT_FAILED)
    os.replace(temp, out)
    return out


def prune(app_id, keep):
    """같은 신청의 예전 내용으로 만든 문서 폴더(개인정보 사본)를 지운다. keep만 남긴다. 지운 개수."""
    count = 0
    try:
        base = private_dir("generated")
    except Refused:
        return 0
    pattern = re.compile(r"\A%d-[a-f0-9]{16}-r[0-9]+\Z" % int(app_id))
    for old in glob.glob(os.path.join(base, "%d-*" % int(app_id))):
        if old == keep or not pattern.match(os.path.basename(old)) or os.path.islink(old):
            continue
        shutil.rmtree(old, ignore_errors=True)
        count += 1
    return count


def folder_for(app, template=None):
    template = template or formtpl.for_data(app.data)
    # 판 1은 폴더 이름이 예전과 같아야 한다(이미 만든 문서를 다시 쓴다). 다른 판은 그 판의 지문을 넣는다.
    mark = TEMPLATE_SHA if formtpl.is_legacy(template) else "t%d:%s" % (template.pk, formtpl.fingerprint(template))
    payload = "|".join([json.dumps(app.data, ensure_ascii=False, sort_keys=True), mark,
                        json.dumps(converter_config(), ensure_ascii=False, sort_keys=True)])
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
    return private_dir("generated", f"{app.pk}-{digest}{SUFFIX}")


def document(app, fmt):
    """그 신청의 문서 파일 경로를 돌려준다. 없으면 만든다."""
    if rules.is_purged(app):
        raise Refused("보관 완료 신청은 내려받을 수 없습니다.")
    if fmt not in FORMATS:
        raise Refused("출력 형식 오류")
    template = formtpl.for_data(app.data)
    source = template_file() if formtpl.is_legacy(template) else formtpl.file_path(template)
    folder = folder_for(app, template)
    try:
        os.makedirs(folder, mode=0o700, exist_ok=True)
    except OSError:
        raise Refused("저장 공간 오류")
    target = os.path.join(folder, "application." + fmt)
    lock = open(os.path.join(folder, "generation.lock"), "a")
    try:
        if fcntl:
            fcntl.flock(lock, fcntl.LOCK_EX)
        if not os.path.isfile(target):
            filled = os.path.join(folder, "application.hwpx")
            if not os.path.isfile(filled):
                pending = os.path.join(folder, "pending.hwpx")
                try:
                    fill(app.data, pending, source, template)
                    os.replace(pending, filled)
                finally:
                    if os.path.isfile(pending):
                        os.unlink(pending)
            if fmt != "hwpx":
                convert(filled, target, fmt)
    finally:
        if fcntl:
            fcntl.flock(lock, fcntl.LOCK_UN)
        lock.close()
    prune(app.pk, folder)
    return target


def preview_bytes(data, template=None):
    """저장하지 않은 입력으로 채운 HWPX의 바이트. 임시 파일은 바로 지운다."""
    folder = private_dir("preview")
    try:
        os.makedirs(folder, mode=0o700, exist_ok=True)
        fd, path = tempfile.mkstemp(prefix="preview-", dir=folder)
        os.close(fd)
    except OSError:
        raise Refused(T("t8ab4d48254f565e8b4d1"))
    try:
        fill(data, path, None, template)
        with open(path, "rb") as fh:
            return fh.read()
    finally:
        if os.path.isfile(path):
            os.unlink(path)


# ── 서명 칸 위치(전자서명, 결정 P018) ─────────────────────────────────────────────────────
# 서명 그림은 브라우저 안에서만 PDF에 얹는다(static/applications/esign.js). 서버는 서명 없는 PDF와 「(날인)」 글자의 자리만 알려 준다.
# 자리는 본문 길이에 따라 달라지므로(쪽이 넘어가기도 한다) 채운 문서를 변환 도구의 배치 덤프로 읽어 찾는다.
SIGN_MARK = "(날인)"
SIGN_WIDTHS = (0.3, 1.0, 1.0, 0.3)   # 「(」「날」「인」「)」의 너비(글자 높이의 배수) — 합 2.6
SIGN_KEYS = ("applicant", "approver")   # 문서에 나오는 순서: 신청인, 확인자(부서장)
SLOT_SECONDS = 30
PX_TO_PT = 0.75   # 배치 덤프는 96dpi 화소, PDF는 72dpi 포인트


def _runs(node, found):
    if isinstance(node, dict):
        if node.get("type") == "TextRun":
            found.append(node)
        for child in node.get("children") or []:
            _runs(child, found)


def sign_slots(app):
    """{"applicant": {"page", "x", "y"}, "approver": {…}} — 그 신청 문서(PDF)에서 「(날인)」 글자의 가운데(PDF 포인트, 왼쪽 아래 원점).
    찾지 못한 칸은 빠진다. 결과는 문서 폴더에 slots.json으로 둔다(문서와 함께 지워진다)."""
    filled = document(app, "hwpx")
    folder = os.path.dirname(filled)
    cache = os.path.join(folder, "slots.json")
    if os.path.isfile(cache):
        try:
            with open(cache, encoding="utf-8") as fh:
                saved = json.load(fh)
            if isinstance(saved, dict) and all(key in saved for key in SIGN_KEYS):   # 다 찾은 결과만 다시 쓴다
                return saved
        except (OSError, ValueError):
            pass
    cfg = converter_config()
    if not os.access(cfg["bin"], os.X_OK):
        raise Refused(MSG_NO_TOOL)
    work = tempfile.mkdtemp(prefix="slots-", dir=folder)
    slots = {}
    try:
        try:
            code = subprocess.run([cfg["bin"], "export-render-tree", filled, "-o", work], stdin=subprocess.DEVNULL,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=SLOT_SECONDS).returncode
        except (subprocess.TimeoutExpired, OSError):
            code = -1
        if code != 0:
            raise Refused("서명 칸 위치를 계산하지 못했습니다.")
        found = []
        for page, name in enumerate(sorted(n for n in os.listdir(work) if n.endswith(".json"))):
            with open(os.path.join(work, name), encoding="utf-8") as fh:
                tree = json.load(fh)
            height = float((tree.get("bbox") or {}).get("h") or 0)
            runs = []
            _runs(tree, runs)
            # 글자 묶음(줄·글꼴이 바뀌면 끊긴다)을 문서 순서대로 이어 붙여 「(날인)」을 찾는다. 이름·소속이 길어 서명 줄이 넘어가면
            # 「(날」/「인)」처럼 묶음 사이에서 갈리기 때문이다(운영의 옛 신청에서 봤다). 자리는 「)」가 든 묶음에서 잡는다:
            # 묶음 전체의 상자만 알 수 있으므로 그 끝에서, 그 묶음에 든 표시 글자들 너비의 절반만큼 들어온 곳이 가운데다.
            texts = [str(run.get("text", "")) for run in runs]
            starts, joined = [], ""
            for text in texts:
                starts.append(len(joined))
                joined += text
            at = joined.find(SIGN_MARK)
            while at != -1:
                end = at + len(SIGN_MARK)   # 「)」 바로 뒤
                index = max(i for i, start in enumerate(starts) if start < end)
                run, text = runs[index], texts[index]
                inside = min(len(SIGN_MARK), end - starts[index])   # 이 묶음에 든 표시 글자 수(뒤에서부터)
                tail = len(text) - (end - starts[index])
                box = run.get("bbox") or {}
                size = float(box.get("h") or 0)
                center_x = float(box.get("x") or 0) + float(box.get("w") or 0) - size * (sum(SIGN_WIDTHS[-inside:]) / 2 + 0.5 * tail)
                center_y = float(box.get("y") or 0) + size / 2
                at = joined.find(SIGN_MARK, end)
                found.append({"page": page, "x": round(center_x * PX_TO_PT, 1), "y": round((height - center_y) * PX_TO_PT, 1)})
        slots = dict(zip(SIGN_KEYS, found))
    finally:
        shutil.rmtree(work, ignore_errors=True)
    if len(slots) < len(SIGN_KEYS):   # 못 찾은 결과는 적어 두지 않는다(다음에 다시 찾는다)
        return slots
    try:
        with open(cache, "w", encoding="utf-8") as fh:
            json.dump(slots, fh)
    except OSError:
        pass
    return slots
