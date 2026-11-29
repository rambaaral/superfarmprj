"""문서 대조: 운영 PHP 함수(hpc_fill_hwpx) 기준값과 새 사이트가 내려 주는 문서를 견준다.

기준값은 docs/m3/php-ref/ref.php가 운영 소스의 함수를 고치지 않고 돌려 만든 파일이다(testdata/php-ref/*.hwpx).
다시 만들기: 저장소 맨 위에서 `docker compose run --rm php-ref`.

- 웹 사례(_how=web): 신청서 화면으로 저장 → 저장된 내용이 사례와 같은지 확인 → 내려받기 주소로 받은 HWPX를 항목별 원본 바이트로 대조.
- 직접 사례(_how=direct): 화면 검사를 거치지 않은 자료(옮겨 온 자료처럼 항목이 빠졌거나 날짜 형식이 다른 것)를 행으로 넣고 같은 주소로 받아 대조.
  PHP가 만들지 못한 사례(기준 파일 없음)는 새 사이트도 문서를 만들지 않아야 한다.
- HWP·PDF: 내려받기가 성공하고, PHP 쪽 HWPX를 같은 변환 도구로 바꾼 결과와 바이트가 같아야 한다.
"""
import io
import os
import shutil
import zipfile

from django.conf import settings
from django.test import Client
from django.utils import timezone

from applications import documents
from applications.models import Application

from .base import TESTDATA, AppTestCase, cases, form, form_from_case, set_round

REF = TESTDATA / "php-ref"
META = ("_how", "_round_setting")


def body(response):
    return b"".join(response.streaming_content) if response.streaming else response.content


class PhpReferenceTests(AppTestCase):
    def setUp(self):
        super().setUp()
        self.client = Client()
        self.client.force_login(self.owner)
        self.checked = 0

    def assert_same_hwpx(self, name, got_bytes):
        ref = zipfile.ZipFile(REF / f"{name}.hwpx")
        got = zipfile.ZipFile(io.BytesIO(got_bytes))
        self.assertIsNone(got.testzip(), name)
        self.assertEqual(ref.namelist(), got.namelist(), f"{name}: 항목 이름·순서")
        self.assertEqual([i.compress_type for i in ref.infolist()], [i.compress_type for i in got.infolist()], f"{name}: 압축 방식")
        first = got.infolist()[0]
        self.assertEqual((first.filename, first.compress_type), ("mimetype", zipfile.ZIP_STORED), f"{name}: mimetype 맨 앞·무압축")
        for entry in ref.namelist():
            self.assertEqual(ref.read(entry), got.read(entry), f"{name}: {entry} 원본 바이트")
            self.checked += 1

    def save_case(self, name, case):
        if case.get("_round_setting"):
            set_round()
        response = self.client.post("/application/", {**form_from_case(case), "hpc_flow_ajax": "1"})
        self.assertEqual(response.status_code, 200, response.content.decode())
        app = Application.objects.get(pk=response.json()["data"]["id"])
        for key, value in case.items():
            if key not in META:
                self.assertEqual(app.data.get(key), value, f"{name}: 저장된 {key}")
                self.assertIs(type(app.data.get(key)), type(value), f"{name}: 저장된 {key}의 형")
        return app

    def download(self, app, fmt):
        return self.client.get(f"/application-status/?view=download&id={app.pk}&format={fmt}")

    def test_cases_exist(self):
        web = [n for n, c in cases().items() if c["_how"] == "web"]
        self.assertGreaterEqual(len(web), 3)
        for name in web:
            self.assertTrue((REF / f"{name}.hwpx").is_file(), f"PHP 기준값 없음: {name} (docker compose run --rm php-ref)")

    def test_web_saved_application_matches_php(self):
        done = 0
        for name, case in cases().items():
            if case["_how"] != "web":
                continue
            with self.subTest(case=name):
                app = self.save_case(name, case)
                response = self.download(app, "hwpx")
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response["Content-Disposition"], f"attachment; filename*=UTF-8''application-{app.pk}-v1.hwpx")
                self.assert_same_hwpx(name, body(response))
                done += 1
        self.assertGreaterEqual(done, 3)
        self.assertEqual(self.checked, done * 11)  # 묶음 안 항목 11개씩

    def test_direct_rows_match_php_or_fail_like_php(self):
        made = failed = 0
        for name, case in cases().items():
            if case["_how"] != "direct":
                continue
            with self.subTest(case=name):
                now = timezone.now()
                app = Application.objects.create(owner=self.owner, state="draft", data={k: v for k, v in case.items() if k not in META},
                                                 created=now, updated=now)
                response = self.download(app, "hwpx")
                if (REF / f"{name}.hwpx").is_file():
                    self.assertEqual(response.status_code, 200, f"{name}: PHP는 만들었는데 새 사이트가 거절")
                    self.assert_same_hwpx(name, body(response))
                    made += 1
                else:  # PHP가 예외로 멈춘 입력: 새 사이트도 문서를 만들지 않는다
                    self.assertEqual(response.status_code, 400, f"{name}: PHP는 못 만들었는데 새 사이트가 만듦")
                    folder = os.path.join(self.private, "generated")
                    leftovers = [f for d in (os.listdir(folder) if os.path.isdir(folder) else []) if d.startswith(f"{app.pk}-")
                                 for f in os.listdir(os.path.join(folder, d)) if f.startswith("application.")]
                    self.assertEqual(leftovers, [])
                    failed += 1
        self.assertGreaterEqual(made, 10)
        self.assertGreaterEqual(failed, 3)

    def test_hwp_and_pdf_match_conversion_of_php_hwpx(self):
        if not os.access(settings.HPC_RHWP_BIN, os.X_OK):
            self.fail("RHWP 실행 묶음이 연결돼 있지 않다(compose.yaml의 /opt/hpc-runtime).")
        magic = {"hwp": b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", "pdf": b"%PDF-"}
        for name, case in cases().items():
            if case["_how"] != "web":
                continue
            app = self.save_case(name, case)
            for fmt in ("hwp", "pdf"):
                with self.subTest(case=name, format=fmt):
                    response = self.download(app, fmt)
                    self.assertEqual(response.status_code, 200)
                    got = body(response)
                    self.assertTrue(got.startswith(magic[fmt]))
                    self.assertGreater(len(got), 1000)
                    work = os.path.join(self.private, f"ref-{name}-{fmt}")
                    os.makedirs(work)
                    shutil.copy(REF / f"{name}.hwpx", os.path.join(work, "application.hwpx"))
                    expected = documents.convert(os.path.join(work, "application.hwpx"), os.path.join(work, "application." + fmt), fmt)
                    with open(expected, "rb") as fh:
                        self.assertEqual(fh.read(), got, f"{name}.{fmt}: PHP 쪽 HWPX를 변환한 결과와 다르다")


class DocumentRuleTests(AppTestCase):
    def setUp(self):
        super().setUp()
        self.client = Client()
        self.client.force_login(self.owner)

    def test_same_content_is_not_rebuilt_and_old_folders_are_pruned(self):
        app = self.new_draft()
        first = documents.document(app, "hwpx")
        stamp = os.path.getmtime(first)
        self.assertEqual(documents.document(self.fresh(app), "hwpx"), first)
        self.assertEqual(os.path.getmtime(first), stamp)
        self.assertRegex(first, r"/generated/%d-[a-f0-9]{16}-r11/application\.hwpx$" % app.pk)
        self.act(self.owner, "save", app, **{k: v for k, v in form(purpose="바뀐 목적").items() if k != "op"})
        second = documents.document(self.fresh(app), "hwpx")
        self.assertNotEqual(os.path.dirname(first), os.path.dirname(second))
        self.assertFalse(os.path.exists(os.path.dirname(first)), "예전 내용으로 만든 폴더는 지운다")
        self.assertEqual(oct(os.stat(os.path.dirname(second)).st_mode & 0o777), "0o700")

    def test_document_uses_current_saved_content_in_amending(self):
        app = self.build("amending")
        response = self.client.get(f"/application-status/?view=download&id={app.pk}&format=hwpx")
        text = zipfile.ZipFile(io.BytesIO(body(response))).read("Preview/PrvText.txt").decode()
        self.assertIn("고친 목적", text)

    def test_bad_format(self):
        app = self.new_draft()
        response = self.client.get(f"/application-status/?view=download&id={app.pk}&format=docx")
        self.assertEqual(response.status_code, 400)
        self.assertContains(response, '<p class="error" role="alert">출력 형식 오류</p>', status_code=400)
        self.assertNotContains(response, "<table", status_code=400)

    def test_convert_failure_messages_and_hwpx_still_works(self):
        app = self.new_draft()
        with self.settings(HPC_RHWP_BIN="/nonexistent/rhwp"):
            response = self.client.get(f"/application-status/?view=download&id={app.pk}&format=pdf")
            self.assertContains(response, "이 서버에서는 문서 변환 도구를 실행할 수 없습니다. 호스팅의 프로세스 실행 권한을 확인해 주세요.",
                                status_code=400)
            self.assertEqual(self.client.get(f"/application-status/?view=download&id={app.pk}&format=hwpx").status_code, 200)
        with self.settings(HPC_RHWP_BIN="/bin/false"):
            response = self.client.get(f"/application-status/?view=download&id={app.pk}&format=hwp")
            self.assertContains(response, "문서 변환 실패 또는 시간 초과. 관리자에게 알려주세요.", status_code=400)

    def test_convert_time_limit_kills_the_tool(self):
        app = self.new_draft()
        source = documents.document(app, "hwpx")
        script = os.path.join(self.private, "slow.sh")
        with open(script, "w") as fh:
            fh.write("#!/bin/sh\nsleep 30\n")
        os.chmod(script, 0o700)
        from accounts.errors import Refused

        with self.settings(HPC_RHWP_BIN=script), self.assertRaises(Refused) as caught:
            documents.convert(source, os.path.join(os.path.dirname(source), "application.pdf"), "pdf", seconds=0.5)
        self.assertEqual(caught.exception.message, "문서 변환 실패 또는 시간 초과. 관리자에게 알려주세요.")
        self.assertFalse(os.path.exists(os.path.join(os.path.dirname(source), "pending.pdf")))

    def test_template_integrity(self):
        app = self.new_draft()
        broken = os.path.join(self.private, "broken.hwpx")
        with open(broken, "wb") as fh:
            fh.write(b"not the template")
        with self.settings(HPC_TEMPLATE_SOURCE=broken):
            response = self.client.get(f"/application-status/?view=download&id={app.pk}&format=hwpx")
        self.assertContains(response, "양식 파일 무결성 확인 실패", status_code=400)
