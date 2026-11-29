"""글 내용 점검 마무리 4번(2026-11-26): FAQ 176 「제출한 신청서를 수정할 수 있나요?」의 접수 확인 뒤 문의처를 메일로.

신청현황 안내 상자·수정 거절 문구와 맞춘다(사용자 「FAQ와 신청현황 문구 변경」). 두 문장이 지금 글자 그대로 있을 때만 바꾸고,
담당자가 이미 고친 글은 건드리지 않는다. 되돌리면 원래 문장으로 돌아간다.
"""
from django.db import migrations

MAIL = "superfarm@su-pa-fa-mu.com"
SENTENCES = ("고칠 내용이 있으면 {}로 문의해 주세요.", "결과 정정 요청을 이용하거나 {}로 문의합니다.")
NEW = ("고칠 내용이 있으면 " + MAIL + "으로 문의해 주세요.", "결과 정정 요청을 이용하거나 " + MAIL + "으로 문의합니다.")


def _swap(apps, forward):
    Faq = apps.get_model("content", "Faq")
    item = Faq.objects.filter(pk=176).first()
    if item is None:
        return
    body = item.body
    for template, new in zip(SENTENCES, NEW):
        if forward:
            for qna in ("Q&amp;A", "Q&A"):  # 본문에는 「Q&amp;A」로 들어 있다(seed/demo.json)
                body = body.replace(template.format(qna), new)
        else:
            body = body.replace(new, template.format("Q&amp;A"))
    if body != item.body:
        Faq.objects.filter(pk=176).update(body=body)


def forward(apps, schema_editor):
    _swap(apps, True)


def backward(apps, schema_editor):
    _swap(apps, False)


class Migration(migrations.Migration):
    dependencies = [("content", "0003_faq_slug")]
    operations = [migrations.RunPython(forward, backward)]
