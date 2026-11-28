"""Q&A 규칙(M6): 글쓰기·수정·삭제, 담당자 답변, 답변 메일.

기준: docs/m0/parts/D 3절(hpc-kboard-bridge.php, mu-plugin hpc-inline-answers.php). 「PHP」는 그 소스에서 확인한 규칙,
「새 규칙」은 KBoard 안쪽이라 확인하지 못해 M6에서 정한 것이다(docs/m6/기록.md의 Q&A 규칙 표).

- 쓰기: 이메일 확인 회원(PHP). 회원당 1시간에 10건(새 규칙). 새 글은 비공개가 기본(PHP).
- 수정: 글쓴이 본인만, 글쓴이·상태는 그대로(PHP). 담당자가 비공개로 잠근 글은 고쳐도 비공개(PHP).
- 삭제: 글쓴이 본인만, 답변이 달리기 전까지만(새 규칙). 행은 지우지 않고 상태만 「삭제」로 둔다(PHP: 휴지통).
- 답변: 「내용 담당」「사이트 관리자」. 1~10,000자, 저장 잠금 2분, 판 확인(PHP). 관리 화면도 같은 규칙(F).
- 답변 메일: 답변 내용이 바뀔 때마다 글쓴이에게 한 통(F8). 메일 대기열에 넣기만 한다(3회·5분은 대기열 규칙).
"""
import hashlib
import time

from django.conf import settings
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from accounts import limits
from applications import sanitize
from core import texts

from . import access
from .models import HIDDEN, TRASH, VISIBLE, Question

TITLE_MAX = 127
BODY_MAX = 20000
ANSWER_MAX = 10000
LOCK_SECONDS = 120
WRITE_MAX, WRITE_WINDOW = 10, 3600

T = texts.text
STAFF_AUTHOR = "센터 담당자"
# PHP에 직접 적혀 있던 문구(hpc-inline-answers.php, hpc-usability.php, hpc-privacy-guards.php)
MSG_NOT_STAFF = "관리자만 답변할 수 있습니다."
MSG_NOT_FOUND = "문의를 찾을 수 없습니다."
MSG_BUSY = "다른 담당자가 처리 중입니다. 잠시 후 다시 시도해 주세요."
MSG_STALE = "다른 담당자가 답변을 변경했습니다. 새로고침 후 확인해 주세요."
MSG_ANSWER_LENGTH = "답변을 10,000자 이내로 입력해 주세요."
MSG_ANSWER_SAVED = "답변을 저장했습니다."
MSG_SAVED, MSG_UPDATED, MSG_DELETED = "글을 저장했습니다.", "글을 수정했습니다.", "글을 삭제했습니다."
MSG_DENIED = "글을 볼 권한이 없거나 존재하지 않는 글입니다. 비공개 글은 작성자와 관리자만 볼 수 있습니다."
MAIL_STATE = {"sent": "메일 시스템 접수 · 실제 수신 미확인", "retry": "발송 실패 · 재시도 대기", "failed": "발송 실패 · 관리자 확인 필요"}
# 새로 쓴 문구(docs/m6/기록.md)
NEW_BODY_REQUIRED = "내용을 입력해 주세요."
NEW_TOO_LONG = "제목은 127자, 내용은 20,000자 이내로 입력해 주세요."
NEW_RATE = "글을 너무 자주 올렸습니다. 잠시 뒤 다시 시도해 주세요."
NEW_DELETE_FORBIDDEN = "삭제 권한이 없습니다."
NEW_RESTORED = "글을 되살렸습니다."


class Refused(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.message, self.status = message, status


def answer_hash(answer):
    """답변의 판(지금 답변 글자의 SHA-256). 답변 양식이 싣고, 저장할 때 다시 견준다."""
    return hashlib.sha256((answer or "").encode("utf-8")).hexdigest()


def author_label(question):
    """화면에 내는 글쓴이. 담당자가 쓴 글은 이름 대신 「센터 담당자」."""
    author = question.author if question.author_id else None
    if author is not None and author.is_staff:
        return STAFF_AUTHOR
    return question.author_name


def title_label(question):
    """제목 뒤 꼬리표(hpc-usability.php): 「 [답변 완료]」/「 [답변 대기]」."""
    return question.title + (" [답변 완료]" if question.answered else " [답변 대기]")


# ── 글쓴이 쪽 ───────────────────────────────────────────────────────────

def can_write(user):
    return bool(user is not None and user.is_authenticated and user.is_active and user.is_email_verified)


def can_edit(user, question):
    """본인 글 수정(PHP 규칙): 숨겨지거나 지워지지 않은 자기 글. 답변이 달린 뒤에도 고칠 수 있다."""
    return can_write(user) and question.status == VISIBLE and access.is_owner(user, question)


def can_delete(user, question):
    """글 삭제는 담당자(「내용 담당」「사이트 관리자」)만 한다(2026-11-26 사이트 보완 1번). 글쓴이 본인도 지우지 못한다."""
    return access.is_editor(user) and question.status != TRASH


def _clean_post(title, body):
    title, body = sanitize.text_field(title or ""), sanitize.textarea_field(body or "")
    if title == "":
        raise Refused(T("ta1df5e01ab83eece6330"))  # 제목을 입력해 주세요.
    if body == "":
        raise Refused(NEW_BODY_REQUIRED)
    if len(title) > TITLE_MAX or len(body) > BODY_MAX:
        raise Refused(NEW_TOO_LONG)
    return title, body


def create(user, title, body, visibility):
    if not can_write(user):
        raise Refused(T("t3cc59cc56c1f3f1d378b"), 403)  # 작성 권한이 없습니다.
    title, body = _clean_post(title, body)
    if not limits.hit("qna-write", user.pk, WRITE_MAX, WRITE_WINDOW):
        raise Refused(NEW_RATE, 429)
    now = timezone.now()
    return Question.objects.create(author=user, author_name=user.display_name[:60], title=title, body=body,
                                   secret=visibility != "public", created=now, updated=now)


def update(user, uid, title, body, visibility):
    with transaction.atomic():
        question = Question.objects.select_for_update().filter(pk=uid).first()
        if question is None or not can_edit(user, question):
            raise Refused(T("tc7bff45dcbb38631632a"), 403)  # 수정 권한이 없습니다.
        title, body = _clean_post(title, body)
        question.title, question.body = title, body
        if question.private_lock:
            question.secret = True
        elif visibility in ("public", "private"):
            question.secret = visibility != "public"
        question.updated = timezone.now()
        question.save()
        return question


def delete(user, uid):
    """담당자의 글 삭제: 지우지 않고 「삭제」 상태로 둔다(되살릴 수 있다. 탈퇴 처리·메일 기록과 같은 방식).
    목록·상세·마이페이지·챗봇 근거는 access.visible()이 「삭제」를 빼므로 바로 사라진다. 챗봇 색인 조각도 여기서 바로 지우고,
    아직 보내지 않은 그 글의 답변 메일은 취소한다."""
    with transaction.atomic():
        question = Question.objects.select_for_update().filter(pk=uid).first()
        if question is None or not can_delete(user, question):
            raise Refused(NEW_DELETE_FORBIDDEN, 403)
        question.status = TRASH
        question.updated = timezone.now()
        question.save(update_fields=["status", "updated"])
        _forget(question)
        return question


def restore(user, uid):
    """지운 글을 되살린다(관리 화면). 지우기 전 숨김 여부가 남아 있지 않으므로 「숨김」으로 되살린다 — 숨겨 두었던 글이
    되살리기로 공개되지 않게 하고, 다시 보이게 할지는 담당자가 글 고치기 화면에서 정한다(최종 점검 C8, 2026-11-27)."""
    with transaction.atomic():
        question = Question.objects.select_for_update().filter(pk=uid, status=TRASH).first()
        if question is None or not access.is_editor(user):
            raise Refused(NEW_DELETE_FORBIDDEN, 403)
        question.status = HIDDEN
        question.updated = timezone.now()
        question.save(update_fields=["status", "updated"])
        return question


def _forget(question):
    from applications.models import Mail
    from chat.models import ChatChunk

    ChatChunk.objects.filter(doc_key=f"qna:{question.pk}").delete()
    now = timezone.now()
    for row in Mail.objects.select_for_update().filter(kind=Mail.QNA, status=Mail.QUEUED, dedupe__startswith=f"qna:{question.pk}:"):
        row.status = Mail.CANCELLED
        row.log = list(row.log or []) + [{"at": timezone.localtime(now).strftime("%Y-%m-%d %H:%M:%S"), "ok": False, "note": "보내지 않음(글 삭제)"}]
        row.updated = now
        row.save()


# ── 답변 ────────────────────────────────────────────────────────────────

def clean_answer(answer):
    return sanitize.textarea_field(answer if isinstance(answer, str) else "")


def check_answer(answer):
    if answer == "" or len(answer) > ANSWER_MAX:
        raise Refused(MSG_ANSWER_LENGTH)


def queue_mail(question, by):
    """답변 알림을 메일 대기열에 넣는다. 넣지 않는 경우: 글쓴이가 없거나 탈퇴했다, 담당자가 자기 글에 답했다."""
    from applications import mailer
    from applications.models import Mail

    author = question.author if question.author_id else None
    if author is None or author.withdrawn_at or not author.is_active:
        return None
    if by is not None and by.pk == author.pk:
        return None
    link = f"{settings.HPC_SITE_URL.rstrip('/')}/qna/?mod=document&uid={question.pk}"
    return mailer.enqueue(Mail.QNA, user=author, subject=T("tecb0de595a50d65826fe"),
                          body=T("tf87d5c019641ad0e92b0") + link + T("t110939308ad3fcb43e19"),
                          dedupe=f"qna:{question.pk}:{question.answer_version}",
                          meta={"question": question.pk, "answer_version": question.answer_version})


def apply_answer(question, answer, by):
    """답변을 바꾼다(이미 검사한 글자). 바뀌었으면 판 번호를 올리고 메일을 예약한다. 바뀌었는지를 돌려준다."""
    if question.answer == answer:
        return False
    question.answer = answer
    question.answer_version += 1
    question.answered_at, question.answered_by = timezone.now(), by
    question.save(update_fields=["answer", "answer_version", "answered_at", "answered_by"])
    queue_mail(question, by)
    return True


def save_answer(user, uid, version, answer, now=None):
    """글 보기 화면의 답변 저장(hpc_inline_answer_save). 답변이 바뀌었으면 True."""
    if not access.is_editor(user):
        raise Refused(MSG_NOT_STAFF, 403)
    now = int(now if now is not None else time.time())
    rows = Question.objects.filter(pk=uid).exclude(status=TRASH)
    if not uid or not rows.exists():
        raise Refused(MSG_NOT_FOUND)
    # 잠금: 2분 안에 다른 저장이 잡고 있으면 거절하고, 2분이 넘은 잠금(저장하다 멈춘 흔적)은 넘겨받는다.
    if rows.filter(answer_lock_at__lte=now - LOCK_SECONDS).update(answer_lock_at=now) != 1:
        raise Refused(MSG_BUSY)
    try:
        with transaction.atomic():
            question = Question.objects.select_related("author").get(pk=uid)
            if answer_hash(question.answer) != (version or ""):
                raise Refused(MSG_STALE)
            answer = clean_answer(answer)
            check_answer(answer)
            return apply_answer(question, answer, user)
    finally:
        Question.objects.filter(pk=uid, answer_lock_at=now).update(answer_lock_at=0)


def admin_save(user, question, *, title, body, secret, hidden, answer):
    """관리 화면에서 글 하나를 저장한다(hkb_admin). 답변 규칙은 글 보기 화면과 같다(F): 1~10,000자.

    답변이 없는 글은 답변 칸을 비운 채 저장할 수 있다(답변 없음 그대로). 이미 있는 답변을 빈 값으로 지울 수는 없다.
    """
    if not access.is_editor(user):
        raise Refused(MSG_NOT_STAFF, 403)
    title = sanitize.text_field(title or "")
    if title == "":
        raise Refused(T("ta1df5e01ab83eece6330"))
    answer = clean_answer(answer)
    if answer != question.answer:
        check_answer(answer)
    with transaction.atomic():
        question.title, question.body = title[:TITLE_MAX], sanitize.textarea_field(body or "")
        question.secret = bool(secret)
        question.private_lock = bool(secret)
        if question.status != TRASH:
            question.status = HIDDEN if hidden else VISIBLE
        question.updated = timezone.now()
        question.save()
        return apply_answer(question, answer, user)


def mail_state(question):
    """관리 화면의 「이메일 알림: …」. 이 글의 마지막 답변 메일 상태."""
    from applications import mailer
    from applications.models import Mail

    row = Mail.objects.filter(kind=Mail.QNA, meta__question=question.pk).order_by("-pk").first()
    if row is None:
        return T("t371c38636d4f70fab874")  # 발송 이력 없음
    if row.status == Mail.SENT:
        return MAIL_STATE["sent"]
    if row.status == Mail.FAILED:
        return MAIL_STATE["failed"]
    if row.status == Mail.QUEUED and row.tries:
        return MAIL_STATE["retry"]
    return mailer.STATUS_LABELS.get(row.status, row.status)


SEEN_COOKIE, SEEN_SALT, SEEN_MAX = "hpc_qna_seen", "qna-seen", 100


def count_view(request, question):
    """조회수: 한 방문에 글마다 한 번만 올린다.

    로그인한 회원은 세션에 적는다. 비로그인 방문자는 세션을 만들지 않고 서명한 쿠키에 본 글 번호를 적는다(P031 — 예전에는
    쿠키 없는 요청마다 세션 행이 하나씩 생겼다). 쿠키에 적을 목록을 돌려주고(화면이 set_seen_cookie로 싣는다), 적을 것이 없으면 None.
    """
    if request.user.is_authenticated:
        seen = request.session.get("qna_seen", [])
        if question.pk in seen:
            return None
        Question.objects.filter(pk=question.pk).update(views=F("views") + 1)
        question.views += 1
        request.session["qna_seen"] = (seen + [question.pk])[-200:]
        return None
    raw = request.get_signed_cookie(SEEN_COOKIE, default="", salt=SEEN_SALT)
    seen = [int(part) for part in raw.split(".") if part.isdigit()][-SEEN_MAX:]
    if question.pk in seen:
        return None
    Question.objects.filter(pk=question.pk).update(views=F("views") + 1)
    question.views += 1
    return (seen + [question.pk])[-SEEN_MAX:]


def set_seen_cookie(response, seen):
    """브라우저를 닫으면 없어지는 쿠키(한 방문). 게시판 주소에만 보낸다."""
    from django.conf import settings

    response.set_signed_cookie(SEEN_COOKIE, ".".join(str(pk) for pk in seen), salt=SEEN_SALT, path="/qna/", httponly=True,
                               secure=settings.SESSION_COOKIE_SECURE, samesite="Lax")
    return response
