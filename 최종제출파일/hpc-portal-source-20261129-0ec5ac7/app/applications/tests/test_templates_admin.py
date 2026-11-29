"""신청서 양식 관리 화면(/manage/hpc/templates/, 결정 P018): 복제 → 초안 편집 → 시험 출력 → 활성화 → 되돌리기.

게시된 판은 고칠 수 없고, 고친 횟수(revision)가 맞을 때만 저장되며, 시험 출력을 통과한 초안만 활성화된다.
올린 HWPX는 비공개 폴더에 해시 이름으로 두고, 묶음 모양·경로·크기·XML을 검사한다.
"""
import io
import json
import os
import zipfile

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client

from accounts.errors import Refused
from applications import formtpl, mapped, service, uploads
from applications.models import Application, ApplicationTemplate

from .base import AppTestCase, role_member
from .test_form5 import all_text, form5

URL = "/manage/hpc/templates/"


def edit_post(row, **over):
    """편집 화면이 보내는 입력(지금 설정 그대로). over로 일부를 바꾼다."""
    schema = row.schema
    post = {"op": "save", "template": str(row.pk), "revision": str(row.revision), "name": row.name, "form_no": schema.get("form_no", ""),
            "title": schema.get("title", "")}
    for spec in schema["fields"]:
        key = spec["key"]
        post[f"label_{key}"] = spec["label"]
        if spec.get("required"):
            post[f"required_{key}"] = "1"
        for name in ("help", "section", "text"):
            if spec.get(name):
                post[f"{name}_{key}"] = spec[name]
        if "max" in spec:
            post[f"max_{key}"] = str(spec["max"])
        if spec.get("options"):
            post[f"options_{key}"] = "\n".join(f'{o["value"]}|{o["label"]}' for o in spec["options"])
        for unit in spec.get("units") or []:
            post[f"unit_{key}_{unit}"] = "1"
    post["advanced"] = json.dumps({"notice_tables": schema["notice_tables"], "doc": schema["doc"]}, ensure_ascii=False)
    post.update(over)
    return post


def hwpx_file(name="form.hwpx", blob=None):
    if blob is None:
        with open(formtpl.file_path(formtpl.get(formtpl.FORM5_ID)), "rb") as fh:
            blob = fh.read()
    return SimpleUploadedFile(name, blob, content_type="application/octet-stream")


def rezip(change):
    """판 2 파일을 다시 묶으며 change(이름, 바이트) → 바이트(또는 None이면 뺌)로 항목을 바꾼다."""
    out = io.BytesIO()
    with zipfile.ZipFile(formtpl.file_path(formtpl.get(formtpl.FORM5_ID))) as src, zipfile.ZipFile(out, "w") as dst:
        for info in src.infolist():
            blob = change(info.filename, src.read(info.filename))
            if blob is not None:
                dst.writestr(zipfile.ZipInfo(info.filename), blob)
    return out.getvalue()


class TemplateAdminCase(AppTestCase):
    def setUp(self):
        super().setUp()
        formtpl.activate(formtpl.FORM5_ID)
        self.admin = role_member("site-admin@example.org", "사이트 관리자")
        self.c = Client()
        self.c.force_login(self.admin)

    def draft(self):
        return formtpl.clone(formtpl.FORM5_ID, self.admin)

    def text(self, response):
        return response.content.decode()


class AccessTests(TemplateAdminCase):
    def test_only_site_admin(self):
        self.assertEqual(self.c.get(URL).status_code, 200)
        reviewer = Client()
        reviewer.force_login(role_member("reviewer@example.org", "심사 담당"))
        self.assertEqual(reviewer.get(URL).status_code, 403)
        self.assertEqual(reviewer.post(URL, {"op": "clone", "template": "2"}).status_code, 403)
        member = Client()
        member.force_login(self.owner)
        self.assertNotEqual(member.get(URL).status_code, 200)
        self.assertEqual(ApplicationTemplate.objects.count(), 2)
        anonymous = Client(enforce_csrf_checks=True)
        self.assertNotEqual(anonymous.post(URL, {"op": "clone", "template": "2"}).status_code, 200)

    def test_listing_and_links(self):
        page = self.text(self.c.get(URL))
        self.assertIn("기존 2027년 상반기 신청서", page)
        self.assertIn("[별지 제5호 서식] 초고성능컴퓨터 사용자 계정 신청서", page)
        self.assertIn("게시됨 · 새 신청에 쓰는 판", page)
        self.assertIn("no-store", self.c.get(URL)["Cache-Control"])
        self.assertIn('href="/manage/hpc/templates/"', self.text(self.c.get("/manage/hpc/")))
        self.assertIn('href="/manage/hpc/templates/"', self.text(self.c.get("/manage/")))
        self.assertNotIn("<script>", page)   # 인라인 스크립트 없음(CSP)

    def test_csrf_is_enforced(self):
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(self.admin)
        self.assertEqual(strict.post(URL, {"op": "clone", "template": "2"}).status_code, 403)
        self.assertEqual(ApplicationTemplate.objects.count(), 2)


class FlowTests(TemplateAdminCase):
    def test_clone_edit_test_publish_and_roll_back(self):
        response = self.c.post(URL, {"op": "clone", "template": "2"})
        self.assertEqual(response.status_code, 302)
        row = ApplicationTemplate.objects.get(state="draft")
        self.assertEqual((row.name, row.engine, row.is_active, row.tested_hash, row.created_by), (
            "[별지 제5호 서식] 초고성능컴퓨터 사용자 계정 신청서 복사본", "mapped", False, "", self.admin))
        page = self.text(self.c.get(f"{URL}?template={row.pk}"))
        self.assertIn("초안 고치기", page)
        self.assertIn("아직 시험 출력을 통과하지 않았습니다", page)
        self.assertNotIn('value="활성화(새 신청에 쓰기)"', page)

        # 이름·도움말·선택지 이름을 고치고 새 항목(x_team)을 더해 문서의 소속 칸에 함께 인쇄한다
        advanced = {"notice_tables": row.schema["notice_tables"], "doc": json.loads(json.dumps(row.schema["doc"]))}
        for cell in advanced["doc"]["cells"]:
            if cell["cell"] == [2, 2]:
                cell["template"] = "{organization} / {department} ({x_team})"
        response = self.c.post(URL, edit_post(
            row, name="2028년 상반기 신청서", label_programs="7. 이용 프로그램(소프트웨어)", help_programs="예: Python, R",
            options_account_type="운영자|운영자 (센터 직원)\n전용|전용 (농촌진흥청)\n공동활용|공동활용 (대학·공공기관)",
            new_key_0="x_team", new_label_0="연구팀 이름", new_required_0="1", new_max_0="40", advanced=json.dumps(advanced, ensure_ascii=False)))
        self.assertEqual(response.status_code, 302, self.text(response)[:400])
        row.refresh_from_db()
        self.assertEqual((row.name, row.revision, row.tested_hash), ("2028년 상반기 신청서", 2, ""))
        self.assertEqual(formtpl.field(row, "programs")["label"], "7. 이용 프로그램(소프트웨어)")
        self.assertEqual(formtpl.field(row, "x_team"), {"key": "x_team", "type": "text", "label": "연구팀 이름", "required": True, "max": 40})
        self.assertTrue(formtpl.field(row, "privacy")["required"])

        # 시험 전에는 활성화할 수 없다
        self.assertEqual(self.c.post(URL, {"op": "publish", "template": row.pk, "revision": row.revision}).status_code, 400)
        if not os.access(settings.HPC_RHWP_BIN, os.X_OK):
            self.skipTest("문서 변환 도구가 없다")
        self.assertEqual(self.c.post(URL, {"op": "test", "template": row.pk, "revision": row.revision}).status_code, 302)
        row.refresh_from_db()
        self.assertTrue(formtpl.tested(row))
        download = self.c.get(f"{URL}?template={row.pk}&download=hwpx")
        self.assertEqual(download.status_code, 200)
        with zipfile.ZipFile(io.BytesIO(download.content)) as z:
            self.assertIn("가상 연구팀 이름".encode(), z.read("Preview/PrvText.txt"))
        self.assertEqual(self.c.get(f"{URL}?template={row.pk}&download=pdf").content[:5], b"%PDF-")

        # 활성화: 새 신청은 이 판, 앞 판으로 낸 신청은 그대로
        before = Application.objects.get(pk=service.process(self.owner, form5(), {})["id"])
        self.assertEqual(self.c.post(URL, {"op": "publish", "template": row.pk, "revision": row.revision}).status_code, 302)
        row.refresh_from_db()
        self.assertEqual((row.state, row.is_active, formtpl.active_id()), ("published", True, row.pk))
        member = Client()
        member.force_login(self.other)
        form_page = member.get("/application/").content.decode()
        self.assertIn(f'name="template_id" value="{row.pk}"', form_page)
        self.assertIn("7. 이용 프로그램(소프트웨어)", form_page)
        self.assertIn("운영자 (센터 직원)", form_page)
        self.assertIn('<label for="x_team">연구팀 이름</label>', form_page)
        with self.assertRaises(Refused):   # 새 필수 항목이 비면 거절
            service.process(self.other, form5(template_id=str(row.pk), project="새 판 과제"), {})
        new = Application.objects.get(pk=service.process(self.other, form5(template_id=str(row.pk), project="새 판 과제", x_team="벼 유전체팀"), {})["id"])
        self.assertEqual((new.data["_template_id"], new.data["x_team"]), (row.pk, "벼 유전체팀"))
        from applications import documents

        self.assertIn("가상대학교 / 시험학과 (벼 유전체팀)", all_text(documents.document(new, "hwpx")))
        self.assertEqual(self.fresh(before).data["_template_id"], 2)
        self.assertNotIn("(벼", all_text(documents.document(self.fresh(before), "hwpx")))

        # 게시된 판은 고칠 수 없다
        self.assertEqual(self.c.post(URL, edit_post(row, name="몰래 고침")).status_code, 400)
        row.refresh_from_db()
        self.assertEqual(row.name, "2028년 상반기 신청서")
        # 되돌리기: 앞 판을 다시 쓴다
        self.assertEqual(self.c.post(URL, {"op": "activate", "template": "2"}).status_code, 302)
        self.assertEqual(formtpl.active_id(), 2)
        self.assertEqual(list(ApplicationTemplate.objects.filter(is_active=True).values_list("pk", flat=True)), [2])

    def test_stale_revision_and_published_are_refused(self):
        row = self.draft()
        self.assertEqual(self.c.post(URL, edit_post(row, revision="99")).status_code, 400)
        self.assertIn("다른 화면에서 양식이 바뀌었습니다", self.text(self.c.post(URL, edit_post(row, revision="99"))))
        self.assertEqual(self.c.post(URL, edit_post(formtpl.get(2))).status_code, 400)
        self.assertEqual(self.c.post(URL, {"op": "clone", "template": "1"}).status_code, 400)   # 판 1은 복제하지 못한다
        self.assertEqual(self.c.post(URL, {"op": "test", "template": "2", "revision": "1"}).status_code, 400)

    def test_bad_settings_are_refused(self):
        row = self.draft()
        cases = {
            "JSON": {"advanced": "{not json"},
            "모르는 항목": {"advanced": json.dumps({"notice_tables": [1, 3], "doc": {**row.schema["doc"], "cells": [
                {"cell": [2, 2], "kind": "text", "template": "{no_such_field}"}]}})},
            "표 모양": {"advanced": json.dumps({"notice_tables": [1, 3], "doc": {**row.schema["doc"], "rows": 20}})},
            "칸 밖": {"advanced": json.dumps({"notice_tables": [1, 3], "doc": {**row.schema["doc"], "cells": [{"cell": [99, 0], "kind": "sign"}]}})},
            "안내 표": {"advanced": json.dumps({"notice_tables": [9], "doc": row.schema["doc"]})},
            "계정 구분 값": {"options_account_type": "관리자|관리자\n전용|전용\n공동활용|공동활용"},
            "빈 선택지": {"options_domains": ""},
            "빈 이름": {"label_project": ""},
            "새 항목 이름": {"new_key_0": "team", "new_label_0": "팀"},
            "겹친 이름": {"new_key_0": "x_a", "new_label_0": "가", "new_key_1": "x_a", "new_label_1": "나"},
            "글자 수": {"max_purpose": "99999"},
        }
        for name, over in cases.items():
            with self.subTest(case=name):
                self.assertEqual(self.c.post(URL, edit_post(row, **over)).status_code, 400)
        row.refresh_from_db()
        self.assertEqual(row.revision, 1)

    def test_delete_draft(self):
        row = self.draft()
        self.assertEqual(self.c.post(URL, {"op": "delete", "template": row.pk, "revision": row.revision}).status_code, 302)
        self.assertFalse(ApplicationTemplate.objects.filter(pk=row.pk).exists())
        self.assertEqual(self.c.post(URL, {"op": "delete", "template": "2", "revision": "1"}).status_code, 400)
        self.assertTrue(os.path.isfile(formtpl.file_path(formtpl.get(2))))


class UploadTests(TemplateAdminCase):
    def test_valid_file_is_stored_privately_by_hash(self):
        row = self.draft()
        changed = rezip(lambda name, blob: blob.replace("개별통보".encode(), "따로통보".encode()) if name == "Contents/section0.xml" else blob)
        response = self.c.post(URL, {**edit_post(row), "hwpx": hwpx_file(blob=changed)})
        self.assertEqual(response.status_code, 302, self.text(response)[:300])
        row.refresh_from_db()
        self.assertTrue(row.source.startswith("private:") and row.source.endswith(".hwpx"))
        path = formtpl.file_path(row)
        self.assertTrue(path.startswith(uploads.private_dir("templates")))
        self.assertEqual(os.path.basename(path), row.sha256 + ".hwpx")
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
        self.assertIn("따로통보", all_text(path))
        self.assertEqual(mapped.hwpx_shape(path), [(19, 11), (6, 2), (2, 1), (3, 2)])

    def test_bad_files_are_refused(self):
        row = self.draft()
        fake = io.BytesIO()
        with zipfile.ZipFile(fake, "w") as z:
            z.writestr("hello.txt", "x")
        traversal = rezip(lambda name, blob: blob)
        with zipfile.ZipFile(io.BytesIO(traversal), "a") as z:
            pass
        escaped = io.BytesIO(traversal)
        with zipfile.ZipFile(escaped, "a") as z:
            z.writestr("../../escape.txt", "x")
        broken_xml = rezip(lambda name, blob: b"<not-closed" if name == "Contents/section0.xml" else blob)
        no_section = rezip(lambda name, blob: None if name == "Contents/section0.xml" else blob)
        cases = {"zip이 아님": b"%PDF-1.7 not a zip" + b"0" * 200, "HWPX가 아닌 zip": fake.getvalue(), "경로 탐색": escaped.getvalue(),
                 "깨진 XML": broken_xml, "본문 없음": no_section, "너무 큼": b"0" * (formtpl.UPLOAD_MAX_BYTES + 1)}
        for name, blob in cases.items():
            with self.subTest(case=name):
                self.assertEqual(self.c.post(URL, {**edit_post(row), "hwpx": hwpx_file(blob=blob)}).status_code, 400)
        self.assertEqual(self.c.post(URL, {**edit_post(row), "hwpx": hwpx_file(name="form.zip")}).status_code, 400)
        row.refresh_from_db()
        self.assertEqual((row.revision, row.source), (1, "resource:application-v2.hwpx"))
        folder = uploads.private_dir("templates")
        self.assertEqual([n for n in (os.listdir(folder) if os.path.isdir(folder) else [])], [])   # 거절된 파일은 남지 않는다

    def test_external_entity_is_not_resolved(self):
        """양식 XML의 바깥 참조(XXE)는 풀지 않는다: 서버 파일 내용이 문서나 화면으로 새지 않는다."""
        secret = os.path.join(self.private, "secret.txt")
        with open(secret, "w") as fh:
            fh.write("zz-server-secret")

        def inject(name, blob):
            if name != "Contents/section0.xml":
                return blob
            text = blob.decode("utf-8")
            head, rest = text.split("?>", 1)
            return (head + '?>\n<!DOCTYPE x [<!ENTITY leak SYSTEM "file://' + secret + '">]>' + rest.replace("개별통보", "&leak;", 1)).encode()

        row = self.draft()
        response = self.c.post(URL, {**edit_post(row), "hwpx": hwpx_file(blob=rezip(inject))})
        self.assertEqual(response.status_code, 400)   # 문서 형식 선언이 든 묶음은 올릴 때 거절한다
        self.assertIn("DOCTYPE", self.text(response))
        self.assertNotIn("zz-server-secret", self.text(response))
        row.refresh_from_db()
        self.assertEqual((row.revision, row.source), (1, "resource:application-v2.hwpx"))
        folder = uploads.private_dir("templates")
        self.assertEqual([n for n in (os.listdir(folder) if os.path.isdir(folder) else [])], [])
        # 읽개 자체도 바깥 참조를 풀지 않는다(거절 규칙이 없더라도 서버 파일이 문서로 들어가지 않는다)
        from applications.hwpx import _parse

        parsed = _parse(('<?xml version="1.0"?><!DOCTYPE x [<!ENTITY leak SYSTEM "file://' + secret + '">]><x>&leak;</x>').encode())
        self.assertNotIn("zz-server-secret", "".join(parsed.itertext()))
