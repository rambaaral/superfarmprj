"""이용신청 자료. 기준: docs/m0/parts/B-이용신청-심사.md 8절(워드프레스 표 hpc_lab_applications·hpc_lab_scans).

신청 내용은 열이 아니라 data 한 칸(JSON)에 둔다(지금 사이트와 같다). 열로 따로 있는 것은 상태·버전·접수번호·과제 키뿐이다.
이력(history)의 시각(at)은 지금 사이트처럼 서울 시각 문자열(Y-m-d H:i:s)이고 처리자(by)는 회원 번호다.
"""
from django.conf import settings
from django.db import models


class Application(models.Model):
    # 회원 정보가 지워져도(탈퇴 1년 뒤) 신청은 남는다. 그때 신청인은 「탈퇴자」로 보인다(D037·D040).
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                              related_name="applications", verbose_name="신청인")
    state = models.CharField("상태", max_length=30, default="draft", db_index=True)
    version = models.IntegerField("처리 버전", default=1)
    data = models.JSONField("신청 내용", default=dict)  # 양식 판 번호는 data["_template_id"]
    files = models.JSONField("첨부 목록", default=list)
    history = models.JSONField("처리 이력", default=list)
    receipt = models.CharField("접수번호", max_length=40, blank=True, default="", db_index=True)
    project_key = models.CharField("과제 키", max_length=120, blank=True, default="", db_index=True)
    created = models.DateTimeField("만든 때")
    updated = models.DateTimeField("바뀐 때")

    class Meta:
        verbose_name = "이용신청"
        verbose_name_plural = "이용신청"

    def __str__(self):
        return self.receipt or f"작성 중 #{self.pk}"


class Counter(models.Model):
    """번호표와 잠금 행(지금 사이트의 wp_options 행 hpc_receipt_seq_*, hpc_project_lock)."""

    name = models.CharField(max_length=64, primary_key=True)
    value = models.BigIntegerField(default=0)


class Scan(models.Model):
    """첨부 검사 기록(hpc_lab_scans). 검사 실행은 M5의 예약 작업이 한다. 통과(clean) 전에는 내려받을 수 없다."""

    token = models.CharField(max_length=40, primary_key=True)
    ext = models.CharField(max_length=4)
    sha = models.CharField(max_length=64)
    state = models.CharField(max_length=16, default="queued", db_index=True)
    result = models.CharField(max_length=40, blank=True, default="")
    checked = models.BigIntegerField(default=0)
    # M5: 잇달아 난 검사 오류 횟수. 5회가 되면 result를 permanent_error로 두고 다시 검사하지 않는다(담당자 확인 필요).
    tries = models.PositiveSmallIntegerField(default=0)


class Archive(models.Model):
    """신청서 보관 표(hpc_lab_archive). 신청 상태는 그대로 두고 보관 상태만 여기서 바꾼다. 시각은 UTC epoch(초)다.

    규칙은 archive.py, 화면은 /manage/hpc/archive/. 열은 지금 사이트와 같고 notice_waived_version만 새로 넣었다
    (지금 사이트의 옵션 hpca_notice_waive_{id}_{version} 자리).
    """

    app = models.OneToOneField(Application, primary_key=True, on_delete=models.CASCADE, related_name="archive")
    state = models.CharField(max_length=20, default="waiting")
    receipt = models.CharField(max_length=40, blank=True, default="")  # 묶음 이름에 쓰는 번호. 접수번호가 없는 신청은 HPC-DRAFT-…
    decision = models.CharField(max_length=20, blank=True, default="")  # selected·rejected·withdrawn, 결과 없는 신청은 빈 값
    decided_at = models.BigIntegerField(default=0)
    due_at = models.BigIntegerField(default=0)
    retention_until = models.BigIntegerField(default=0)
    gen = models.IntegerField(default=1)
    version = models.IntegerField(default=0)
    export_fingerprint = models.CharField(max_length=64, blank=True, default="")
    bundle_sha256 = models.CharField(max_length=64, blank=True, default="")
    file_sha256 = models.JSONField(default=dict)
    cleanup_files = models.JSONField(default=list)
    lock_owner = models.CharField(max_length=32, blank=True, default="")
    lock_until = models.BigIntegerField(default=0)
    exported_at = models.BigIntegerField(default=0)
    ack_verified_at = models.BigIntegerField(default=0)
    purged_at = models.BigIntegerField(default=0)
    k8_path = models.CharField(max_length=100, blank=True, default="")
    attempts = models.IntegerField(default=0)
    nacks = models.IntegerField(default=0)
    error_code = models.CharField(max_length=40, blank=True, default="")
    resume_state = models.CharField(max_length=20, default="waiting")
    hwpx_only = models.BooleanField(default=False)
    notice_waived_version = models.IntegerField(default=0)
    # P008: 앞 판이 수신 확인을 기다리는 동안 새 판(재제출·결과)이 생겼다. 확인이 오면 새 세대로 다시 내보낸다.
    export_again = models.BooleanField(default=False)

    class Meta:
        verbose_name = "신청서 보관"
        verbose_name_plural = "신청서 보관"
        indexes = [models.Index(fields=["state", "due_at"], name="hpc_archive_work")]


class Setting(models.Model):
    """운영 설정(지금 사이트의 옵션 hpc_app_settings, hpc_intake_round, hpc_notify_settings, hpc_bulk_settings).

    행이 없으면 코드 기본값이다. 읽고 쓰는 규칙은 config.py, 화면은 /manage/hpc/…(manage_views.py).
    묶음 알림의 기준 시각(digest_cursor)도 여기에 둔다.
    """

    key = models.CharField(max_length=64, primary_key=True)
    value = models.JSONField(default=dict)
    updated = models.DateTimeField(auto_now=True)


class SettingLog(models.Model):
    """설정 변경 기록. 설정마다 최근 30건만 남긴다(지금 사이트의 hpc_*_settings_log, hpc_intake_round_log)."""

    key = models.CharField("설정", max_length=64, db_index=True)
    at = models.DateTimeField("바꾼 때")
    by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, verbose_name="바꾼 사람")
    entry = models.JSONField("내용", default=dict)

    class Meta:
        verbose_name = "설정 변경 기록"
        verbose_name_plural = "설정 변경 기록"
        ordering = ["-pk"]


class BulkDraft(models.Model):
    """일괄 메일 미리 보기 단계의 초안(하루 뒤 지운다). 토큰은 최종 보내기의 중복 방지 열쇠로도 쓴다."""

    token = models.CharField(max_length=32, primary_key=True)
    by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    created = models.DateTimeField()
    data = models.JSONField(default=dict)  # round, state, ids, subject, body, n, skipped


class BulkCampaign(models.Model):
    """일괄 메일 한 묶음. 받는 사람은 Mail 행(kind=bulk)이다."""

    token = models.CharField(max_length=32, unique=True)
    by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created = models.DateTimeField()
    subject = models.CharField(max_length=200)
    body = models.TextField()
    filter = models.JSONField(default=dict)  # round, state
    apps = models.IntegerField(default=0)
    n = models.IntegerField(default=0)
    skipped = models.IntegerField(default=0)
    status = models.CharField(max_length=10, default="queued", db_index=True)  # queued 보내는 중 / done / cancelled
    updated = models.DateTimeField()
    cancelled_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    cancelled_at = models.DateTimeField(null=True, blank=True)
    finished = models.DateTimeField(null=True, blank=True)
    scrubbed = models.DateTimeField(null=True, blank=True)  # 받는 사람 가림을 한 때


class Digest(models.Model):
    """담당자 묶음 알림의 하루 기록(지금 사이트의 hpc_digest_day_{Ymd}). 메일은 받는 주소마다 Mail 행 하나(F7)."""

    day = models.DateField(unique=True)
    window_from = models.DateTimeField()
    window_to = models.DateTimeField()
    count = models.IntegerField(default=0)
    items = models.JSONField(default=list)
    to_addr = models.JSONField(default=list)
    status = models.CharField(max_length=10, default="queued")  # queued / sent / failed / none
    updated = models.DateTimeField()


class Mail(models.Model):
    """메일 대기열(F5). 메일 한 통이 한 행이고 이용신청 메일과 Q&A 답변 알림(M6)은 모두 이 표를 거친다.

    웹 요청은 행을 넣기만 한다. 보내는 일은 5분 예약 작업 `python manage.py hpc_send_mail`이 한다(mailer.py):
    최대 3회, 실패하면 5분 뒤 다시, 행 잠금(SELECT … FOR UPDATE SKIP LOCKED)으로 한 통만 나가게 한다.
    """

    RECEIPT, STATUS, CORRECTION, DIGEST, BULK = "receipt", "status", "correction", "digest", "bulk"
    QNA = "qna"  # Q&A 답변 알림(M6, qna.service.queue_mail). 글 번호는 meta["question"]에 있다
    SECURITY = "security"  # 보안 경보·아침 요약(P031, core/alerts.py). 받는 주소는 to에 바로 적는다(환경 변수 HPC_ALERT_TO)
    KIND_LABELS = {RECEIPT: "신청인 접수 확인", STATUS: "처리 상태 안내", CORRECTION: "결과 정정 안내", DIGEST: "담당자 묶음 알림",
                   BULK: "일괄 메일", QNA: "Q&A 답변 알림", SECURITY: "보안 경보"}
    QUEUED, SENT, FAILED, CANCELLED, SKIPPED = "queued", "sent", "failed", "cancelled", "skipped"

    kind = models.CharField("종류", max_length=12, db_index=True)
    # 받는 사람이 회원이면 보낼 때 그 회원의 지금 이메일을 쓴다(지금 사이트와 같다). 묶음 알림은 to에 주소를 바로 적는다.
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    to = models.CharField("받는 사람", max_length=254, blank=True, default="")
    subject = models.TextField("제목")  # 일괄 메일은 바꿔 넣기 뒤의 제목이라 길이가 정해져 있지 않다
    body = models.TextField("본문")
    status = models.CharField("상태", max_length=10, default="queued", db_index=True)
    tries = models.PositiveSmallIntegerField("시도 횟수", default=0)
    next_try = models.DateTimeField("다음 시도 시각", db_index=True)
    log = models.JSONField("기록", default=list)  # [{at, ok, note}]
    application = models.ForeignKey(Application, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    app_version = models.IntegerField(null=True, blank=True)
    # 같은 신청·같은 버전에는 같은 종류의 알림을 한 번만 만든다(지금 사이트의 옵션 이름 hpc_status_notice_{id}_{version}).
    dedupe = models.CharField(max_length=80, unique=True, null=True, blank=True)
    campaign = models.ForeignKey(BulkCampaign, null=True, blank=True, on_delete=models.CASCADE, related_name="mails")
    digest = models.ForeignKey(Digest, null=True, blank=True, on_delete=models.CASCADE, related_name="mails")
    meta = models.JSONField(default=dict)
    created = models.DateTimeField("만든 때")
    updated = models.DateTimeField("갱신")
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "메일 대기열"
        verbose_name_plural = "메일 대기열"
        indexes = [models.Index(fields=["status", "next_try"])]


class ApplicationTemplate(models.Model):
    """신청서 양식의 판(결정 P018). 신청은 data["_template_id"]로 자기 판을 가리키고, 문서 출력·미리보기·입력 검사는 그 판을 따른다.

    - 게시된(published) 판은 고치지 않는다(그 판으로 낸 신청의 문서가 달라지면 안 된다). 고치려면 복제해 초안(draft)을 만든다.
    - engine: legacy = 판 1 전용(hwpx.fill_hwpx, 옛 PHP와 바이트까지 같다. 편집 불가) / mapped = schema의 칸 좌표대로 채운다(mapped.py).
    - source: 양식 HWPX의 자리. "resource:<파일>" = 저장소의 applications/resources/, "private:<파일>" = 비공개 폴더의 templates/.
    - tested_hash: 시험 출력을 통과했을 때의 지문(파일 해시 + schema + revision). 지금 지문과 같아야 활성화할 수 있다.
    규칙은 formtpl.py, 관리 화면은 /manage/hpc/templates/.
    """

    DRAFT, PUBLISHED = "draft", "published"
    LEGACY, MAPPED = "legacy", "mapped"

    name = models.CharField("이름", max_length=120)
    state = models.CharField("상태", max_length=10, default=DRAFT)
    engine = models.CharField("채우는 방식", max_length=10, default=MAPPED)
    revision = models.PositiveIntegerField("고친 횟수", default=1)
    schema = models.JSONField("입력 항목과 칸 좌표", default=dict)
    source = models.CharField("양식 파일", max_length=120)
    sha256 = models.CharField("양식 파일 해시", max_length=64)
    tested_hash = models.CharField("시험 출력 지문", max_length=64, blank=True, default="")
    is_active = models.BooleanField("새 신청에 쓰는 판", default=False)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField("만든 때")
    updated_at = models.DateTimeField("바뀐 때")

    class Meta:
        verbose_name = "신청서 양식"
        verbose_name_plural = "신청서 양식"
        ordering = ["pk"]

    def __str__(self):
        return f"{self.pk}. {self.name}"
