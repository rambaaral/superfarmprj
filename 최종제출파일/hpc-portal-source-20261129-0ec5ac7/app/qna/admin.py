"""Q&A 관리 화면(/manage/qna/question/). 「내용 담당」과 「사이트 관리자」가 쓴다(권한은 마이그레이션 0002).

지금 사이트의 「게시판 관리 › 문의 Q&A」(hkb_admin) 자리: 목록(비공개만·숨김만·답변 없는 것만 거름, 제목·내용 검색)과
글 하나의 제목·내용·비공개·답변·숨김 저장. 답변 규칙은 글 보기 화면과 같다(service.admin_save). 글을 새로 만들지는 않는다.
삭제(2026-11-26 사이트 보완 1번): 글 고치기 화면의 「삭제」 단추와 목록의 「선택한 Q&A 삭제」(Django 기본 삭제 화면·확인 그대로).
실제로는 행을 지우지 않고 「삭제」 상태로 바꾼다(service.delete — 챗봇 색인 조각·보내지 않은 답변 메일도 정리). 「삭제됨」 거름에서 되살린다.
"""
from django import forms
from django.contrib import admin, messages

from core import texts

from . import service
from .models import HIDDEN, TRASH, Question

T = texts.text


class StateFilter(admin.SimpleListFilter):
    title = "거름"
    parameter_name = "status"

    def lookups(self, request, model_admin):
        return [("private", "비공개만"), ("hidden", "숨김만"), ("unanswered", "답변 없는 것만"), ("trash", "삭제됨")]

    def queryset(self, request, queryset):
        if self.value() == "trash":
            return queryset.filter(status=TRASH)
        queryset = queryset.exclude(status=TRASH)
        if self.value() == "private":
            return queryset.filter(secret=True)
        if self.value() == "hidden":
            return queryset.filter(status=HIDDEN)
        if self.value() == "unanswered":
            return queryset.filter(answer="")
        return queryset


class QuestionForm(forms.ModelForm):
    hidden = forms.BooleanField(label=T("t849ed40f75deb146529f").strip(), required=False)
    version = forms.CharField(widget=forms.HiddenInput, required=False)

    class Meta:
        model = Question
        fields = ("title", "body", "secret", "answer")
        widgets = {"answer": forms.Textarea(attrs={"rows": 8, "maxlength": service.ANSWER_MAX})}
        help_texts = {"answer": T("tff90816843482eefadfe")}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            self.fields["hidden"].initial = self.instance.status == HIDDEN
            self.fields["version"].initial = self._version(self.instance)

    @staticmethod
    def _version(question):
        return service.answer_hash(f"{question.title}\n{question.body}\n{question.secret}\n{question.status}\n{question.answer}")

    def clean(self):
        data = super().clean()
        current = Question.objects.filter(pk=self.instance.pk).first()
        if current is None or self._version(current) != data.get("version"):
            raise forms.ValidationError(T("tc006dca9a9e01195b27c"))  # 다른 곳에서 변경되었습니다…
        answer = service.clean_answer(data.get("answer", ""))
        if answer != current.answer and (answer == "" or len(answer) > service.ANSWER_MAX):
            self.add_error("answer", service.MSG_ANSWER_LENGTH)
        return data


@admin.register(Question)
class QuestionAdmin(admin.ModelAdmin):
    form = QuestionForm
    list_display = ("title", "visibility", "state", "author_id_label", "created")
    list_filter = (StateFilter,)
    search_fields = ("title", "body")
    list_per_page = 25
    ordering = ("-pk",)
    fields = ("author_info", "title", "body", "secret", "answer", "mail_state", "hidden", "version")
    readonly_fields = ("author_info", "mail_state")

    actions = ["restore_selected"]

    def get_queryset(self, request):
        # 목록은 거름(StateFilter)이 「삭제됨」을 가른다. 글 하나 고치기 화면은 지운 글을 열지 않는다.
        rows = super().get_queryset(request)
        return rows if request.resolver_match and request.resolver_match.url_name.endswith("_changelist") else rows.exclude(status=TRASH)

    def get_actions(self, request):
        actions = super().get_actions(request)
        if request.GET.get("status") == "trash":
            actions.pop("delete_selected", None)
        else:
            actions.pop("restore_selected", None)
        return actions

    def has_delete_permission(self, request, obj=None):
        # 지우는 사람은 Q&A 담당자(내용 담당·사이트 관리자)뿐 — 화면 단추와 같은 판정(service.can_delete). 이미 지운 글은 다시 못 지운다.
        from . import access

        return access.is_editor(request.user) and (obj is None or obj.status != TRASH)

    def delete_model(self, request, obj):
        service.delete(request.user, obj.pk)

    def delete_queryset(self, request, queryset):
        for pk in queryset.exclude(status=TRASH).values_list("pk", flat=True):
            service.delete(request.user, pk)

    def response_delete(self, request, obj_display, obj_id):
        response = super().response_delete(request, obj_display, obj_id)
        self.message_user(request, "「삭제됨」 거름에서 되살릴 수 있습니다.", messages.INFO)
        return response

    @admin.action(description="선택한 글 되살리기")
    def restore_selected(self, request, queryset):
        done = 0
        for pk in queryset.filter(status=TRASH).values_list("pk", flat=True):
            try:
                service.restore(request.user, pk)
                done += 1
            except service.Refused as error:
                self.message_user(request, error.message, messages.ERROR)
                return
        self.message_user(request, f"{done}개 글을 숨김 상태로 되살렸습니다. 다시 보이게 하려면 글의 숨김을 풀어 주세요.", messages.SUCCESS)

    def has_add_permission(self, request):
        return False

    @admin.display(description=T("t50cee238f4b72d21cadd"))
    def visibility(self, obj):
        return T("te79eae03696aad798bb1") if obj.secret else T("t9d1ba9f49a6e6992f15d")

    @admin.display(description=T("te10195a1239fb321327b"))
    def state(self, obj):
        if obj.status == TRASH:
            return "삭제됨"
        if obj.status == HIDDEN:
            return T("t0eeb676f581789493719")
        return T("t69b0fad0fe5bd72b257d") if obj.answered else T("td953c55f09131cfe7c55")

    @admin.display(description="작성자 ID")
    def author_id_label(self, obj):
        return obj.author_id or 0

    @admin.display(description="작성자 ID · 작성 시각")
    def author_info(self, obj):
        return f"{obj.author_id or 0} · {obj.created:%Y-%m-%d %H:%M}" if obj.pk else ""

    @admin.display(description=T("t3dd023f9b3bae7722898").strip(" :"))
    def mail_state(self, obj):
        return service.mail_state(obj) if obj.pk else ""

    def save_model(self, request, obj, form, change):
        data = form.cleaned_data
        current = Question.objects.select_related("author").get(pk=obj.pk)
        service.admin_save(request.user, current, title=data["title"], body=data["body"], secret=data["secret"],
                           hidden=data["hidden"], answer=data.get("answer", ""))
