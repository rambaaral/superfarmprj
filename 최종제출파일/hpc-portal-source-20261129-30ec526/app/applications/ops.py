"""예약 작업 묶음(M5). 지금 사이트의 operations-cron.php 자리.

    python manage.py hpc_tick      5분마다: 메일 대기열 → 첨부 검사 → 보관 → 임시 파일 정리
    python manage.py hpc_hourly    1시간마다: 가입 대기·횟수 제한·로그인 실패 기록 정리, 탈퇴 1년 지난 회원 정보 삭제

- 한 단계가 실패해도 다음 단계는 돈다(단계마다 따로 잡는다).
- 겹쳐 돌지 않는다: 비공개 폴더의 잠금 파일(flock, 기다리지 않음). 앞 실행이 아직 돌고 있으면 그냥 끝낸다.
- 마지막 실행 시각과 단계별 결과를 설정 행(ops_tick, ops_hourly)에 적는다. 운영 화면 /manage/hpc/operations/ 가 보여 준다.
- 모든 단계가 성공한 실행의 시각은 따로 적는다(ops_tick_ok, ops_hourly_ok). 그 시각이 기한(5분 작업 15분, 1시간 작업 2시간)보다
  오래되면 warnings()가 경고 문장을 돌려주고, 관리 화면 첫 쪽과 운영 화면이 보여 준다(예약 작업이 멈췄거나 계속 실패하는 경우).
- 메일 발송 설정이 로컬 전용(locmem·파일·콘솔·dummy)이면 hpc_tick은 메일 단계를 건너뛴다.
  그런 설정에서는 실제로 보내지 않으면서 대기열 행이 「보냄」으로 바뀌기 때문이다(docs/m4/기록.md의 주의).
"""
import logging
import os
import platform
import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from django.conf import settings

from .models import Setting

log = logging.getLogger(__name__)

LOCAL_MAIL_BACKENDS = ("locmem", "filebased", "console", "dummy")
MAIL_SKIPPED = "건너뜀: 메일 발송 설정이 로컬 전용({})이라 메일 대기열을 보내지 않았습니다."
LOCKED = "건너뜀: 앞선 실행이 아직 돌고 있습니다."
# 성공한 실행이 이 시간(초)보다 오래되면 경고한다. 5분 작업은 세 번, 1시간 작업은 두 번 거른 것이다.
STALE_SECONDS = {"tick": 15 * 60, "hourly": 2 * 3600}
JOB_LABELS = {"tick": "5분 예약 작업(hpc_tick)", "hourly": "1시간 예약 작업(hpc_hourly)"}
NEW_NEVER = "{}이 성공한 기록이 없습니다. 예약 작업(crontab)이 걸려 있는지 확인하세요."
NEW_STALE = "{}이 {} 이후 성공하지 못했습니다({}째). 예약 작업과 「HPC 운영 점검」의 단계별 결과를 확인하세요."
LOG_MAX_BYTES = 5 * 1024 * 1024


def mail_is_local():
    """메일 발송 설정이 로컬 전용이면 그 이름, 아니면 빈 문자열."""
    backend = str(getattr(settings, "EMAIL_BACKEND", ""))
    for name in LOCAL_MAIL_BACKENDS:
        if f".{name}." in backend:
            return name
    return ""


def _mail():
    local = mail_is_local()
    if local:
        return MAIL_SKIPPED.format(local)
    from . import mailer

    return mailer.run()


def _scan():
    from . import scanner

    return scanner.tick()


def _archive():
    from . import archive

    return archive.run()


def _temp():
    from . import cleanup

    return cleanup.run()


def _members():
    from accounts import signup, withdrawal

    result = signup.cleanup()
    result["members"] = withdrawal.purge_expired()
    return result


def _logs():
    """예약 작업 기록 파일(HPC_LOG_DIR의 *.log)이 5MB를 넘으면 이름 끝에 .1을 붙여 한 벌만 남기고 새로 시작한다."""
    folder = getattr(settings, "HPC_LOG_DIR", "")
    rotated = 0
    if folder and os.path.isdir(folder):
        for name in sorted(os.listdir(folder)):
            path = os.path.join(folder, name)
            if name.endswith(".log") and os.path.isfile(path) and not os.path.islink(path) and os.path.getsize(path) > LOG_MAX_BYTES:
                os.replace(path, path + ".1")
                rotated += 1
    return {"rotated": rotated}


def _chat_index():
    """AI 챗봇 검색 색인 맞추기(P020). 새 처리가 꺼져 있으면 아무것도 하지 않는다(표도 건드리지 않고 외부 요청도 없다)."""
    from chat import index

    if not index.pipeline_on():
        return "꺼짐"
    return index.reindex()


def _inbox():
    """담당자 메일함 동기화(P022). 메일함 설정이 없으면 아무것도 하지 않는다(메일 서버에 연결하지 않는다)."""
    from staffmail import sync

    return sync.tick()


def _sessions():
    """만료된 로그인 세션 행을 지운다(P031. Django의 clearsessions와 같은 일)."""
    from django.contrib.sessions.models import Session
    from django.utils import timezone

    return {"expired": Session.objects.filter(expire_date__lt=timezone.now()).delete()[0]}


def _integrity():
    """파일 무결성 점검(P031). 기준 목록이 없으면 아무것도 보지 않는다. 다른 것을 찾아도 이 단계는 성공으로 끝난다
    (실패로 끝내면 「예약 작업이 멈췄다」는 경고와 섞인다) — 찾은 것은 warnings()가 따로 알린다."""
    from core import integrity

    result = integrity.run()
    return result["state"] if result.get("state") else {"found": result["count"], "full": int(result["full"])}


def _security():
    """보안 점검(P031): 권한 계정이 기록 없이 바뀌었는지, 5분 작업이 멈췄는지, 아침 요약, 오래된 감사 기록 지우기."""
    from core import alerts, audit

    return {"changed": audit.snapshot_check(), "cron": alerts.watch("tick"), "summary": alerts.daily_summary(), "purged": audit.purge()}


def _watch():
    """1시간 작업이 멈췄으면 바로 알린다(P031). 5분 작업과 1시간 작업이 서로를 본다."""
    from core import alerts

    return {"cron": alerts.watch("hourly")}


TICK_STEPS = [("mail", "메일 대기열", _mail), ("scan", "첨부 검사", _scan), ("archive", "신청서 보관", _archive),
              ("temp", "임시 파일 정리", _temp), ("chat", "챗봇 색인", _chat_index), ("inbox", "담당자 메일함", _inbox),
              ("watch", "1시간 작업 감시", _watch)]
HOURLY_STEPS = [("members", "회원 정리", _members), ("sessions", "세션 정리", _sessions), ("logs", "기록 파일 정리", _logs),
                ("integrity", "파일 무결성", _integrity), ("security", "보안 점검", _security)]
STEP_LABELS = {key: label for key, label, _fn in TICK_STEPS + HOURLY_STEPS}


def _run(name, steps, write):
    from . import scanner

    with scanner.file_lock(name + ".lock") as lock:
        if lock is None:
            write(LOCKED)
            return None
        started = time.time()
        record = {"at": time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(started)), "python": platform.python_version(),
                  "ok": True, "steps": []}
        for key, label, step in steps:
            began = time.monotonic()
            try:
                out = step()
                ok = True
            except Exception as error:  # noqa: BLE001 - 한 단계가 실패해도 다음 단계는 돈다
                log.exception("%s %s", name, key)
                out, ok = "오류: " + type(error).__name__, False
                record["ok"] = False
            text = out if isinstance(out, str) else " ".join(f"{k}={v}" for k, v in (out or {}).items())
            record["steps"].append({"key": key, "ok": ok, "out": text[:500], "seconds": round(time.monotonic() - began, 1)})
            write(f"{name} {key}({label}): {'' if ok else '실패 · '}{text}")
        record["seconds"] = round(time.time() - started, 1)
        short = name.replace("hpc_", "")
        Setting.objects.update_or_create(key="ops_" + short, defaults={"value": record})
        if record["ok"]:
            Setting.objects.update_or_create(key=f"ops_{short}_ok", defaults={"value": {"at": record["at"]}})
        return record


def steps_for(name):
    """단계 목록(시험이 바꿔 끼울 수 있게 이름으로 찾는다)."""
    return TICK_STEPS if name == "hpc_tick" else HOURLY_STEPS


def tick(write=lambda line: None):
    return _run("hpc_tick", steps_for("hpc_tick"), write)


def hourly(write=lambda line: None):
    return _run("hpc_hourly", steps_for("hpc_hourly"), write)


def last(name):
    row = Setting.objects.filter(pk="ops_" + name).first()
    return row.value if row and isinstance(row.value, dict) else {}


def last_ok(name):
    """모든 단계가 성공한 마지막 실행의 시각(UTC datetime). 없으면 None."""
    row = Setting.objects.filter(pk=f"ops_{name}_ok").first()
    try:
        return datetime.fromisoformat(row.value["at"]) if row else None
    except (KeyError, TypeError, ValueError):
        return None


def _age_text(seconds):
    minutes = int(seconds // 60)
    if minutes < 120:
        return f"{minutes}분"
    hours = minutes // 60
    return f"{hours}시간" if hours < 48 else f"{hours // 24}일"


def warnings(now=None):
    """예약 작업이 기한 안에 성공하지 못했을 때의 경고 문장들(없으면 빈 목록). 관리 화면 첫 쪽과 운영 화면이 쓴다."""
    now = now or datetime.now(timezone.utc)
    out = []
    for name, limit in STALE_SECONDS.items():
        at = last_ok(name)
        if at is None:
            out.append(NEW_NEVER.format(JOB_LABELS[name]))
            continue
        age = (now - at).total_seconds()
        if age > limit:
            out.append(NEW_STALE.format(JOB_LABELS[name], at.astimezone(ZoneInfo("Asia/Seoul")).strftime("%Y-%m-%d %H:%M"),
                                        _age_text(age)))
    try:   # 파일 무결성(P031): 마지막 점검이 기준과 다른 것을 찾았을 때만
        from core import integrity

        out += integrity.warnings()
    except Exception:  # noqa: BLE001
        log.exception("파일 무결성 경고를 읽지 못했다")
    try:   # 담당자 메일함(P022): 켜져 있는데 동기화가 멈췄을 때만
        from staffmail import sync as mail_sync

        out += mail_sync.warnings()
    except Exception:  # noqa: BLE001 - 경고를 읽다 실패해도 관리 화면은 그린다
        log.exception("메일함 경고를 읽지 못했다")
    return out
