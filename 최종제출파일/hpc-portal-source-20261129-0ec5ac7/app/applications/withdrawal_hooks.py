"""탈퇴와 이용신청의 연결(accounts.withdrawal의 blockers·erasers에 등록한다).

- 막는 사유: 상태가 작성 중·선정·미선정·철회가 아닌 본인 신청이 하나라도 있으면 탈퇴할 수 없다(parts/A-회원.md 2-5, withdrawal.php:34-36).
- 지우는 것: 한 번도 제출하지 않은 작성 중 신청(조정자 판단). 나머지 신청은 남고 신청인은 「탈퇴자」로 보인다(D037·D040).
"""
from django.db import transaction

from accounts import withdrawal

from . import archive, rules, uploads
from .models import Application

BLOCKED = ("진행 중인 신청이 있어 탈퇴할 수 없습니다. 접수·심사·보완 처리가 끝난 뒤 다시 시도하거나, "
           "전문가 검토 전이면 신청을 철회한 뒤 다시 시도해 주세요.")


def blocker(user):
    busy = Application.objects.filter(owner=user).exclude(state__in=rules.WITHDRAWAL_FREE_STATES).exists()
    return BLOCKED if busy else None


def eraser(user):
    """계정을 닫는 트랜잭션 안에서 부른다. 파일은 커밋 뒤에 지운다."""
    for app in Application.objects.select_for_update().filter(owner=user, state="draft"):
        if not rules.deletable(app) or archive.started(app):  # 보관이 시작된 신청은 보관 절차가 끝낸다
            continue
        app_id, files = app.pk, list(app.files or [])
        app.delete()
        transaction.on_commit(lambda app_id=app_id, files=files: uploads.delete_app_files(app_id, files))


def register():
    if blocker not in withdrawal.blockers:
        withdrawal.blockers.append(blocker)
    if eraser not in withdrawal.erasers:
        withdrawal.erasers.append(eraser)
