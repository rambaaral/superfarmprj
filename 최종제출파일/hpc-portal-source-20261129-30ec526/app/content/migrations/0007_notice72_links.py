"""공지 72 「2027 상반기 … 수요조사 안내」의 깨진 링크 정리(2026-11-26 사이트 보완 6번, 사용자 「/application/ 교체 또는 죽은 PDF 링크 삭제」).

- 맨 앞의 옛 첨부 페이지 링크(rel="attachment wp-att-121" — 옛 워드프레스 첨부 페이지라 지금은 404)는 이용신청(/application/)으로 바꾼다.
- 「[파일]」 아래의 PDF 링크가 옛 주소(/wp-content/uploads/…, 404)일 때만 지우고, 그러면 빈 「[파일]」 제목과 그 앞 빈 문단도 지운다.
  운영 글은 PDF가 이미 /media/uploads/…(정상)로 옮겨져 있어 그대로 남는다(2026-11-26 반영 전 확인 — 운영에서 바뀌는 것은 첫 링크 하나).
글이 지금 모양 그대로일 때만 바꾼다. 되돌리기는 하지 않는다(되돌려도 404 링크가 될 뿐이다. 필요하면 반영 전 DB 백업에서 본문을 꺼낸다).
"""
import re

from django.db import migrations

ATTACHMENT = re.compile(r'<a href="[^"]*" rel="attachment wp-att-121">([^<]*)</a>')
FILES = re.compile(r'(?:<p>(?:\xa0|&nbsp;)</p>\s*)?<p><strong>\[파일\]</strong></p>\s*(?:<p><a href="[^"]*/wp-content/uploads/[^"]*">[^<]*</a></p>\s*)+')


def fix(body):
    body = ATTACHMENT.sub(r'<a href="/application/">\1</a>', body, count=1)
    return FILES.sub("", body, count=1).rstrip() + ("\n" if body.endswith("\n") else "")


def forward(apps, schema_editor):
    Notice = apps.get_model("content", "Notice")
    item = Notice.objects.filter(pk=72).first()
    if item is not None:
        body = fix(item.body)
        if body != item.body:
            Notice.objects.filter(pk=72).update(body=body)


class Migration(migrations.Migration):
    dependencies = [("content", "0006_faq_pf_units")]
    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
