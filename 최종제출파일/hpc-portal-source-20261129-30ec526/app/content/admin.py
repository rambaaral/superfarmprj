"""글 관리 화면(/manage/content/…). 「내용 담당」과 「사이트 관리자」 그룹이 쓴다(권한은 마이그레이션 0002가 붙인다).

지금 사이트의 관리 화면(공지·일정·알림판·FAQ 편집)과 같은 항목을 고친다. 본문은 저장할 때 허용 목록으로 걸러진다(models.save).
"""
from django import forms
from django.conf import settings
from django.contrib import admin
from django.db import models
from django.utils.html import format_html

from . import images
from .models import Banner, Event, Faq, FaqCategory, Image, Notice


@admin.register(Notice)
class NoticeAdmin(admin.ModelAdmin):
    list_display = ("title", "status", "published_at")
    list_filter = ("status",)
    search_fields = ("title", "body")
    fields = ("title", "body", "status", "published_at", "chatbot_exclude")


@admin.register(Event)
class EventAdmin(admin.ModelAdmin):
    list_display = ("title", "period", "status")
    list_filter = ("status",)
    search_fields = ("title", "body")
    fields = ("title", "body", "start", "end", "status", "chatbot_exclude")

    @admin.display(description="기간")
    def period(self, obj):
        return f"{obj.start} ~ {obj.end}"


class _ImageFormMixin:
    """올린 그림을 검사하고 가로·세로를 적는다. 그림 칸 이름은 image_field."""

    image_field = "image"

    def _clean_image(self):
        upload = self.cleaned_data.get(self.image_field)
        if upload and hasattr(upload, "read") and getattr(upload, "_committed", False) is False:
            _, self.instance.width, self.instance.height = images.validate_upload(upload)
            if hasattr(self.instance, "variants"):
                self.instance.variants = []  # 새 그림에는 크기별 사본이 없다
        return upload


class BannerForm(_ImageFormMixin, forms.ModelForm):
    class Meta:
        model = Banner
        fields = ("title", "image", "notice", "order", "status")

    def clean_image(self):
        return self._clean_image()


@admin.register(Banner)
class BannerAdmin(admin.ModelAdmin):
    form = BannerForm
    list_display = ("__str__", "linked_notice", "order", "status")
    list_filter = ("status",)

    @admin.display(description="연결 공지사항")
    def linked_notice(self, obj):
        return obj.notice.title if obj.notice_id else ""


@admin.register(FaqCategory)
class FaqCategoryAdmin(admin.ModelAdmin):
    """FAQ 분류(2026-11-26 사이트 보완 2번). 글이 있는 분류는 지우지 못한다 — 지우려 하면 Django가 막고 그 글 목록을 보여 준다.
    먼저 FAQ 목록에서 글의 분류를 바꾼다(목록에서 바로 고칠 수 있다)."""
    list_display = ("name", "order", "faq_count", "intro")
    list_editable = ("order",)
    fields = ("name", "order", "intro", "link_url", "link_label")

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(faq_total=models.Count("faqs"))

    @admin.display(description="글 수", ordering="faq_total")
    def faq_count(self, obj):
        return obj.faq_total


@admin.register(Faq)
class FaqAdmin(admin.ModelAdmin):
    list_display = ("title", "category", "order", "status")
    list_editable = ("category", "order")
    list_filter = ("category", "status")
    search_fields = ("title", "body")
    fields = ("title", "body", "category", "note", "order", "status")


class ImageForm(_ImageFormMixin, forms.ModelForm):
    image_field = "file"

    class Meta:
        model = Image
        fields = ("file", "title")

    def clean_file(self):
        return self._clean_image()


@admin.register(Image)
class ImageAdmin(admin.ModelAdmin):
    form = ImageForm
    list_display = ("__str__", "address", "size_label", "created")
    readonly_fields = ("address",)

    @admin.display(description="주소(본문의 img src에 넣는 값)")
    def address(self, obj):
        return format_html("<code>{}{}</code>", settings.MEDIA_URL, obj.file.name) if obj.pk and obj.file else ""

    @admin.display(description="크기")
    def size_label(self, obj):
        return f"{obj.width}×{obj.height}" if obj.width else ""
