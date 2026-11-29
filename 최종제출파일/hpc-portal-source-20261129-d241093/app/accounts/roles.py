"""담당자 역할(기능 목록 Q2). 그룹 세 개와 권한 판정을 한 곳에 둔다.

- 사이트 관리자: 심사 담당의 전부 + 결과 정정 승인·반려, 운영·회차·사유·알림 설정, 일괄 메일, 회원·IP 차단 관리.
- 심사 담당: 전체 신청 보기, 접수 확인·검토·심의·선정·미선정·보완 요청·철회 요청 처리, 담당자 확정 값, 결과 정정 요청, 알림 기록 보기.
- 내용 담당: 공지·일정·알림판·FAQ·Q&A 답변(M6에서 쓴다. 지금은 그룹만 있다).

판정 규칙(docs/m4/기록.md 2절):
- is_superuser는 전부 된다.
- 그 밖에는 「담당자 계정(is_staff)이면서 그 그룹에 들어 있는」 사람만 역할을 가진다. 그룹이 없는 is_staff는 아무 역할이 없다.
- 닫힌 계정(is_active 아님)과 탈퇴한 계정은 역할이 없다.
그룹은 데이터 마이그레이션(accounts 0003)이 만든다.
"""
SITE_ADMIN = "사이트 관리자"
REVIEWER = "심사 담당"
CONTENT = "내용 담당"
GROUPS = [SITE_ADMIN, REVIEWER, CONTENT]


def _usable(user):
    return bool(user and user.is_authenticated and user.is_active and not getattr(user, "withdrawn_at", None))


def group_names(user):
    """그 회원의 그룹 이름(요청 한 번에 한 번만 읽는다)."""
    cached = getattr(user, "_hpc_group_names", None)
    if cached is None:
        cached = frozenset(user.groups.values_list("name", flat=True))
        user._hpc_group_names = cached
    return cached


def _has(user, *names):
    if not _usable(user):
        return False
    if user.is_superuser:
        return True
    return bool(user.is_staff and group_names(user).intersection(names))


def is_site_admin(user):
    return _has(user, SITE_ADMIN)


def is_reviewer(user):
    """심사 동작을 할 수 있는 사람: 심사 담당 또는 사이트 관리자."""
    return _has(user, REVIEWER, SITE_ADMIN)


def is_content_editor(user):
    """내용 담당 또는 사이트 관리자(M6에서 쓴다)."""
    return _has(user, CONTENT, SITE_ADMIN)

