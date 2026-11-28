"""글(M6): 공지·일정·알림판·FAQ. 기준: docs/m0/parts/D-글-QnA-챗봇-공통.md 1절(워드프레스 글 종류 hpc_notice·hpc_event·hpc_banner·hkc_faq).

- 상태는 「공개」와 「초안」 둘이다(워드프레스의 발행·초안). 글 비밀번호는 옮기지 않는다.
- 본문은 저장할 때 허용 목록으로 거른 HTML이다(html.clean). 화면은 그 HTML을 그대로 낸다.
- 번호(pk)는 주소에 쓰인다: 공지 /notices/?notice_id=N, FAQ /faq/#faq-N. 자료 이전(M8) 때 옛 번호를 그대로 넣는다.
"""
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

from core import texts

from . import html
from .files import upload_name

PUBLISH, DRAFT = "publish", "draft"
STATUS = [(PUBLISH, "공개"), (DRAFT, "초안")]
HTML_HELP = "HTML을 쓸 수 있습니다. 저장할 때 스크립트와 허용되지 않는 요소·속성은 지워집니다."


def make_slug(title):
    """워드프레스가 제목에서 만드는 주소 이름의 줄인 판: 소문자, 문장 부호 제거, 공백은 「-」."""
    import re

    slug = re.sub(r"[^\w\s-]", "", (title or "").lower(), flags=re.UNICODE)
    return re.sub(r"[\s_-]+", "-", slug).strip("-")[:200]


def upload_path(instance, filename):
    return upload_name(filename)


class Notice(models.Model):
    title = models.CharField("제목", max_length=200)
    body = models.TextField("본문", blank=True, help_text=HTML_HELP)
    status = models.CharField("상태", max_length=10, choices=STATUS, default=PUBLISH, db_index=True)
    published_at = models.DateTimeField("발행일", default=timezone.now, db_index=True)
    chatbot_exclude = models.BooleanField("챗봇 검색에서 제외", default=False)
    created = models.DateTimeField("만든 때", auto_now_add=True)
    updated = models.DateTimeField("바뀐 때", auto_now=True)

    class Meta:
        verbose_name = "공지사항"
        verbose_name_plural = "센터 공지사항"
        ordering = ["-published_at", "-pk"]

    def __str__(self):
        return self.title

    def save(self, *args, **kwargs):
        self.body = html.clean(self.body)
        super().save(*args, **kwargs)

    @property
    def url(self):
        return f"/notices/?notice_id={self.pk}"

    @property
    def date_label(self):
        return timezone.localtime(self.published_at).strftime("%Y.%m.%d")


class Event(models.Model):
    title = models.CharField("제목", max_length=200)
    body = models.TextField("설명", blank=True, help_text=HTML_HELP)
    start = models.DateField("시작일")
    end = models.DateField("종료일", help_text="하루 일정은 시작일과 같은 날짜를 넣습니다.")
    status = models.CharField("상태", max_length=10, choices=STATUS, default=PUBLISH, db_index=True)
    chatbot_exclude = models.BooleanField("챗봇 검색에서 제외", default=False)
    created = models.DateTimeField("만든 때", auto_now_add=True)
    updated = models.DateTimeField("바뀐 때", auto_now=True)

    class Meta:
        verbose_name = "일정"
        verbose_name_plural = "센터 일정"
        ordering = ["title", "pk"]

    def __str__(self):
        return self.title

    def clean(self):
        if self.start and self.end and self.end < self.start:
            # 「시작일과 종료일을 확인하세요. 종료일은 시작일보다 빠를 수 없습니다.」
            raise ValidationError(texts.text("tc3da6381201fb592e41d"))

    def save(self, *args, **kwargs):
        self.body = html.clean(self.body)
        super().save(*args, **kwargs)


class Banner(models.Model):
    title = models.CharField("제목", max_length=200, blank=True, help_text="그림의 대체 글로 씁니다. 비우면 연결한 공지사항의 제목을 씁니다.")
    image = models.FileField("그림", upload_to=upload_path, max_length=255, blank=True)
    width = models.PositiveIntegerField(default=0, editable=False)
    height = models.PositiveIntegerField(default=0, editable=False)
    # 크기별 사본 [{"file": 미디어 폴더 안 경로, "w": 가로, "h": 세로}, …]. 관리 화면에서 올린 그림에는 없다(원본만 낸다).
    variants = models.JSONField(default=list, blank=True, editable=False)
    order = models.IntegerField("순서", default=0, help_text="작은 수가 먼저 나옵니다.")
    notice = models.ForeignKey(Notice, null=True, blank=True, on_delete=models.SET_NULL, verbose_name="연결 공지사항",
                               limit_choices_to={"status": PUBLISH})
    status = models.CharField("상태", max_length=10, choices=STATUS, default=PUBLISH, db_index=True)
    created = models.DateTimeField("만든 때", default=timezone.now, editable=False)
    updated = models.DateTimeField("바뀐 때", auto_now=True)

    class Meta:
        verbose_name = "알림판 이미지"
        verbose_name_plural = "센터 알림판"
        ordering = ["order", "-created", "-pk"]

    def __str__(self):
        return self.title or (self.notice.title if self.notice_id else f"알림판 #{self.pk}")

    def clean(self):
        # 「공개된 공지사항과 특성 이미지를 모두 지정해 주세요.」 — 공개로 저장할 때만 요구한다(초안은 비워 둘 수 있다).
        if self.status == PUBLISH and (not self.image or not self.notice_id or self.notice.status != PUBLISH):
            raise ValidationError(texts.text("t095c20f622d225030bfa"))


class FaqCategory(models.Model):
    """FAQ 분류(2026-11-26 사이트 보완 2번). 관리 화면에서 더하고 고치고 지운다. 글이 있는 분류는 지울 수 없다(Faq.category PROTECT).

    key: 옛 워드프레스 분류 값에 「wp:」를 붙인 것(wp:·wp:g1–wp:g5). 자료 이전·시드가 분류를 찾을 때만 쓴다. 새로 만든 분류는 비어 있다.
    """
    name = models.CharField("이름", max_length=40, unique=True)
    order = models.IntegerField("순서", default=0, help_text="작은 수가 먼저 나옵니다.")
    intro = models.CharField("안내 문장", max_length=200, blank=True, help_text="분류 맨 위에 작게 보이는 한 줄(선택).")
    link_url = models.URLField("안내 링크 주소", blank=True)
    link_label = models.CharField("안내 링크 글자", max_length=40, blank=True)
    key = models.CharField(max_length=20, blank=True, default="", editable=False, db_index=True)

    class Meta:
        verbose_name = "FAQ 분류"
        verbose_name_plural = "FAQ 분류"
        ordering = ["order", "pk"]

    def __str__(self):
        return self.name


def first_category():
    """분류를 고르지 않으면 순서가 가장 앞인 분류(관리 화면의 처음 선택값이기도 하다)."""
    return FaqCategory.objects.order_by("order", "pk").values_list("pk", flat=True).first()


class Faq(models.Model):
    title = models.CharField("질문", max_length=200)
    body = models.TextField("답", blank=True, help_text=HTML_HELP)
    order = models.IntegerField("순서", default=0, help_text="작은 수가 먼저 나옵니다.")
    category = models.ForeignKey(FaqCategory, verbose_name="분류", on_delete=models.PROTECT, related_name="faqs", default=first_category)
    note = models.CharField("안내 표시", max_length=100, blank=True)
    # 단일 글 주소(/?hkc_faq=<slug>)의 이름. 비어 있으면 질문에서 만든다(make_slug). 자료 이전(M8) 때 옛 값을 넣는다.
    slug = models.CharField(max_length=200, blank=True, default="", editable=False, db_index=True)
    status = models.CharField("상태", max_length=10, choices=STATUS, default=PUBLISH, db_index=True)
    created = models.DateTimeField("만든 때", auto_now_add=True)
    updated = models.DateTimeField("바뀐 때", auto_now=True)

    class Meta:
        verbose_name = "FAQ"
        verbose_name_plural = "FAQ"
        ordering = ["order", "pk"]

    def __str__(self):
        return self.title

    @property
    def single_slug(self):
        return self.slug or make_slug(self.title)

    def save(self, *args, **kwargs):
        self.body = html.clean(self.body)
        super().save(*args, **kwargs)


class Image(models.Model):
    """본문에 넣을 그림. 관리 화면에서 올리고, 목록에 보이는 주소를 본문의 <img src="…">에 넣는다."""

    file = models.FileField("그림", upload_to=upload_path, max_length=255)
    title = models.CharField("설명", max_length=200, blank=True)
    width = models.PositiveIntegerField(default=0, editable=False)
    height = models.PositiveIntegerField(default=0, editable=False)
    created = models.DateTimeField("올린 때", auto_now_add=True)

    class Meta:
        verbose_name = "본문 그림"
        verbose_name_plural = "본문 그림"
        ordering = ["-pk"]

    def __str__(self):
        return self.title or self.file.name
