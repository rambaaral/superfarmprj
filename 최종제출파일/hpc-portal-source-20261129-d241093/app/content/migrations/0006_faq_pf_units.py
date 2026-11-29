"""성능 단위 표기를 PF·TF로(2026-11-26 사이트 보완 3번, 사용자 「FAQ의 표기를 바꾸기」). 센터 소개와 같은 기준.

FAQ 213·215·221의 PFLOPS를 PF로 바꾼다. 213은 단위를 처음 설명하는 곳이라 「PF(페타플롭스, PFLOPS)」로 한 번 풀어 쓴다.
문장이 지금 글자 그대로 있을 때만 바꾸고(담당자가 고친 글은 그대로), 되돌리면 원래 문장이 된다.
"""
from django.db import migrations

CHANGES = {
    213: [("성능을 나타내는 PFLOPS는 초당 연산 횟수의 단위입니다. 1 PFLOPS는 초당", "성능을 나타내는 PF(페타플롭스, PFLOPS)는 초당 연산 횟수의 단위입니다. 1 PF는 초당")],
    215: [("연산 성능은 2.9 PFLOPS,", "연산 성능은 2.9 PF,")],
    221: [("총합 성능은 323 PFLOPS였으며", "총합 성능은 323 PF였으며")],
}


def _apply(apps, forward):
    Faq = apps.get_model("content", "Faq")
    for pk, pairs in CHANGES.items():
        item = Faq.objects.filter(pk=pk).first()
        if item is None:
            continue
        body = item.body
        for old, new in pairs:
            body = body.replace(old, new) if forward else body.replace(new, old)
        if body != item.body:
            Faq.objects.filter(pk=pk).update(body=body)


class Migration(migrations.Migration):
    dependencies = [("content", "0005_faq_category")]
    operations = [migrations.RunPython(lambda apps, se: _apply(apps, True), lambda apps, se: _apply(apps, False))]
