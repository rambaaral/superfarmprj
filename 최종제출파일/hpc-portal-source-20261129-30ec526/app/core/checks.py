"""배치 전 확인(Django 점검). `migrate`와 `check --database default`가 돌린다.

운영 DB 서버의 기본 글자 집합은 latin1이다(2026-11-24 조회). DB를 그대로 만들면 표가 latin1로 생겨 한글이 들어가지 않는다.
그래서 표를 만들기 전에 DB의 기본 글자 집합이 utf8mb4인지 보고, 아니면 멈춘다.
"""
from django.conf import settings
from django.core.checks import Error, Tags, Warning, register
from django.db import connections

FIX = "DB를 만든 직후(표를 만들기 전)에 `ALTER DATABASE <이름> CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci`를 실행한다. docs/h/배치-절차.md"


@register(Tags.database)
def database_charset(app_configs, databases=None, **kwargs):
    if not databases or "default" not in databases:
        return []
    with connections["default"].cursor() as cursor:
        cursor.execute("SELECT @@character_set_database, @@collation_database")
        charset, collation = cursor.fetchone()
    if charset != "utf8mb4":
        return [Error(f"DB의 기본 글자 집합이 utf8mb4가 아니다({charset}, {collation}). 이대로 표를 만들면 한글이 저장되지 않는다.", hint=FIX, id="hpc.E001")]
    return []


@register(Tags.security, deploy=True)
def csp_enforced(app_configs, **kwargs):
    """운영에서 CSP가 막는 모드가 아니면 배치 점검(check --deploy)이 알린다(P031). 기본값이 report라 환경 파일에서
    HPC_CSP_MODE 줄이 빠지면 말없이 막지 않는 상태로 돌기 때문이다."""
    found = []
    if not settings.DEBUG and not settings.HPC_ALERT_TO:
        found.append(Warning("HPC_ALERT_TO가 비어 있습니다. 보안 경보와 아침 요약 메일이 가지 않습니다.",
                             hint="환경 파일에 HPC_ALERT_TO=받을 주소(쉼표로 여러 개)를 적는다.", id="hpc.W011"))
    if not settings.DEBUG and settings.HPC_CSP_MODE != "enforce":
        return found + [Warning(f"HPC_CSP_MODE가 enforce가 아닙니다(지금: {settings.HPC_CSP_MODE}). 내용 보안 정책이 위반을 막지 않습니다.",
                        hint="환경 파일에 HPC_CSP_MODE=enforce를 적는다.", id="hpc.W010")]
    return found
