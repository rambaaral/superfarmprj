"""이용신청 화면: 권한, 이동, CSRF, 화면별 허용 동작, 목록·검색·쪽 나눔, 내려받기, 미리보기, 마이페이지, 옛 주소.

기준: docs/m0/parts/B-이용신청-심사.md 1·9절, 지금 사이트 portal.php·lab.php.
"""
import io
import json
import re
import zipfile
from urllib.parse import quote

from django.test import Client
from django.utils import timezone
from django.utils.html import escape

from accounts.models import RateBucket
from applications.models import Application, Scan

from .base import PDF, AppTestCase, form, member, no_round, set_round, set_settings, upload

ACCESS = "이 신청에 접근할 권한이 없습니다."
WRONG_SCREEN = "이 화면에서 처리할 수 없는 요청입니다."


def body(response):
    return b"".join(response.streaming_content) if response.streaming else response.content


class ViewCase(AppTestCase):
    def setUp(self):
        super().setUp()
        self.c = Client()
        self.c.force_login(self.owner)
        self.o = Client()
        self.o.force_login(self.other)
        self.s = Client()
        self.s.force_login(self.staff)

    def html(self, client, url, status=200):
        response = client.get(url)
        self.assertEqual(response.status_code, status, url)
        return response.content.decode()

    def ajax(self, client, url, data):
        return client.post(url, {**data, "hpc_flow_ajax": "1"})

    def op(self, app, op, **extra):
        app = self.fresh(app)
        return {"op": op, "id": str(app.pk), "version": str(app.version), **extra}


class GateTests(ViewCase):
    def test_anonymous_goes_to_login_panel_with_return_address(self):
        anon = Client()
        for url in ("/application/", "/application/?view=apply&id=3", "/application-status/", "/application-status/?view=detail&id=3",
                    "/application-status/?view=download&id=3&format=pdf"):
            with self.subTest(url=url):
                response = anon.get(url)
                self.assertEqual(response.status_code, 302)
                self.assertEqual(response["Location"], "/my-page/?redirect_to=" + quote("http://testserver" + url, safe=""))
                self.assertIn("no-store", response["Cache-Control"])
        self.assertEqual(anon.post("/application/", form()).status_code, 302)
        self.assertEqual(anon.post("/application/preview/", form()).status_code, 302)
        self.assertEqual(Application.objects.count(), 0)

    def test_login_panel_explains_why(self):
        anon = Client()
        html = anon.get("/my-page/?redirect_to=" + quote("http://testserver/application/", safe="")).content.decode()
        self.assertIn("이용신청은 로그인한 뒤 이용할 수 있습니다.", html)
        html = anon.get("/my-page/?redirect_to=" + quote("http://testserver/application-status/", safe="")).content.decode()
        self.assertIn("신청현황은 로그인한 뒤 이용할 수 있습니다.", html)

    def test_unverified_member_goes_to_join(self):
        unverified = Client()
        unverified.force_login(member("unverified@example.org", verified=False))
        for method, url in (("get", "/application/"), ("get", "/application-status/"), ("post", "/application/"),
                            ("post", "/application-status/"), ("post", "/application/preview/"),
                            ("get", "/application-status/?view=download&id=1&format=hwpx")):
            with self.subTest(method=method, url=url):
                response = getattr(unverified, method)(url, form() if method == "post" else {})
                self.assertEqual((response.status_code, response["Location"]), (302, "/join/"))
        self.assertEqual(Application.objects.count(), 0)

    def test_staff_passes_without_email_verification(self):
        self.assertEqual(self.s.get("/application/").status_code, 200)
        self.assertEqual(self.s.get("/application-status/").status_code, 200)

    def test_csrf_is_required(self):
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(self.owner)
        app = self.new_draft()
        for url, data in (("/application/", form()), ("/application-status/", self.op(app, "delete", confirm_delete="1")),
                          ("/application/preview/", form())):
            with self.subTest(url=url):
                response = strict.post(url, data)
                self.assertEqual(response.status_code, 403)
                self.assertContains(response, "화면이 만료되었습니다. 새로고침 후 다시 진행해 주세요.", status_code=403)
        self.assertEqual(Application.objects.count(), 1)
        # 화면 스크립트가 보낸 요청(hpc_flow_ajax=1)은 JSON으로 답한다
        response = strict.post("/application/", {**form(), "hpc_flow_ajax": "1"})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json(), {"success": False, "data": {"message": "요청 인증이 만료되었습니다. 새로고침 후 다시 시도해 주세요."}})
        # 화면에서 받은 값으로는 통과한다
        page = strict.get("/application/").content.decode()
        token = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', page).group(1)
        response = strict.post("/application/", {**form(project_no="PJ-CSRF"), "csrfmiddlewaretoken": token, "hpc_flow_ajax": "1"})
        self.assertEqual(response.status_code, 200)

    def test_headers(self):
        for url in ("/application/", "/application-status/"):
            response = self.c.get(url)
            self.assertEqual(response["Cache-Control"], "no-cache, must-revalidate, max-age=0, no-store, private")
            self.assertEqual(response["X-Robots-Tag"], "noindex, nofollow")

    def test_only_get_head_post(self):
        self.assertEqual(self.c.put("/application/").status_code, 405)
        self.assertEqual(self.c.delete("/application-status/").status_code, 405)
        # 미리보기는 POST 전용 — 주소창으로 열면 405 대신 공통 404 화면(2026-11-26 사이트 보완 6번). 비로그인도 로그인 화면이 아니라 404.
        for client in (self.c, Client()):
            response = client.get("/application/preview/")
            self.assertEqual(response.status_code, 404)
            self.assertContains(response, "error404", status_code=404)


class AllowedOpsTests(ViewCase):
    """화면별 허용 동작(portal.php:45-46)."""

    def test_application_page_accepts_only_save(self):
        app = self.build("submitted")
        for op in ("submit", "transition", "reopen", "cancel_amend", "withdraw", "delete", "staff", "correction_request",
                   "correction_decide", "", "nope"):
            with self.subTest(op=op):
                response = self.ajax(self.c, "/application/", self.op(app, op, confirm_withdraw="1"))
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json(), {"success": False, "data": {"message": WRONG_SCREEN}})
        self.assertEqual(self.fresh(app).state, "submitted")

    def test_status_page_does_not_accept_save(self):
        response = self.ajax(self.c, "/application-status/", form())
        self.assertEqual(response.json(), {"success": False, "data": {"message": WRONG_SCREEN}})
        response = self.ajax(self.c, "/application-status/", {"op": "nope"})
        self.assertEqual(response.json()["data"]["message"], WRONG_SCREEN)
        self.assertEqual(Application.objects.count(), 0)

    def test_status_page_accepts_its_ops(self):
        app = self.new_draft()
        response = self.c.post("/application-status/", {**self.op(app, "submit", attest="1"),
                                                        "signed": upload(), "hpc_flow_ajax": "1"})
        self.assertEqual(response.status_code, 200, response.content.decode())
        self.assertEqual(response.json(), {"success": True, "data": {
            "redirect": f"/application-status/?view=detail&id={app.pk}&saved=1&result=submit", "id": app.pk, "op": "submit",
            "result": "submit", "notice": None}})
        for op, extra, result in (("reopen", {}, "reopen"), ("withdraw", {"confirm_withdraw": "1"}, "withdraw")):
            response = self.ajax(self.c, "/application-status/", self.op(app, op, **extra))
            self.assertEqual((response.status_code, response.json()["data"]["result"]), (200, result))
        self.assertEqual(self.fresh(app).state, "withdrawn")

    def test_my_page_accepts_nothing(self):
        app = self.new_draft()
        response = self.c.post("/my-page/", self.op(app, "delete", confirm_delete="1"))
        self.assertContains(response, WRONG_SCREEN, status_code=400)
        self.assertTrue(Application.objects.filter(pk=app.pk).exists())

    def test_staff_ops_over_http(self):
        """담당자 양식은 M4에서 붙지만 주소는 이미 동작을 받는다: 담당자만 되고, 회원은 문구로 거절된다."""
        app = self.build("submitted")
        for client, expected in ((self.c, "관리자만 심사 상태를 변경할 수 있습니다."), (self.o, ACCESS)):
            response = self.ajax(client, "/application-status/", self.op(app, "transition", next="received"))
            self.assertEqual((response.status_code, response.json()["data"]["message"]), (400, expected))
        for client in (self.c, self.o):
            for op in ("staff", "correction_decide"):
                response = self.ajax(client, "/application-status/", self.op(app, op, alloc_nodes="1"))
                self.assertEqual(response.json()["data"]["message"], "관리자만 심사 상태를 변경할 수 있습니다.")
        self.assertEqual(self.fresh(app).state, "submitted")
        response = self.ajax(self.s, "/application-status/", self.op(app, "transition", next="received"))
        self.assertEqual((response.status_code, response.json()["data"]["result"]), (200, "transition"))
        self.assertEqual(self.fresh(app).state, "received")


class OwnershipTests(ViewCase):
    """남의 신청 보기·저장·내려받기·첨부 내려받기 거절(9절)."""

    def test_other_member_is_refused_everywhere(self):
        app = self.build("submitted")
        self.mark_clean(app)
        token = app.files[0]["token"]
        self.assertEqual(self.o.get(f"/application-status/?view=detail&id={app.pk}").status_code, 403)   # QA 2026-11-26: 200이었다
        for url, code in ((f"/application-status/?view=detail&id={app.pk}", 403), (f"/application/?view=apply&id={app.pk}", 403)):
            html = self.html(self.o, url, code)
            self.assertIn(f'<p class="error" role="alert">{ACCESS}</p>', html)
            self.assertNotIn("시험용 가상 과제", html)
            self.assertNotIn("홍길동", html)
        for url in (f"/application-status/?view=download&id={app.pk}&format=hwpx",
                    f"/application-status/?view=download&id={app.pk}&format=pdf",
                    f"/application-status/?view=download&id={app.pk}&file={token}"):
            response = self.o.get(url)
            self.assertEqual(response.status_code, 403)   # 권한 없음은 403(QA 2026-11-26: 400이었다)
            self.assertFalse(response.streaming)
            self.assertIn(ACCESS, response.content.decode())
            self.assertNotIn("Content-Disposition", response.headers)
        response = self.ajax(self.o, "/application/", {**form(purpose="남이 고침"), "id": str(app.pk), "version": str(app.version)})
        self.assertEqual((response.status_code, response.json()["data"]["message"]), (400, ACCESS))
        for op in ("submit", "reopen", "cancel_amend", "withdraw", "delete", "correction_request"):
            response = self.ajax(self.o, "/application-status/", self.op(app, op, confirm_withdraw="1", confirm_delete="1"))
            self.assertEqual((response.status_code, response.json()["data"]["message"]), (400, ACCESS), op)
        response = self.o.post("/application/preview/", {**form(), "application_id": str(app.pk)})
        self.assertEqual((response.status_code, response.json()), (400, {"message": ACCESS}))
        after = self.fresh(app)
        self.assertEqual((after.state, after.version, after.data), (app.state, app.version, app.data))
        self.assertNotIn("시험용 가상 과제", self.html(self.o, "/application-status/"))
        self.assertNotIn("시험용 가상 과제", self.html(self.o, "/my-page/"))

    def test_missing_application_looks_the_same_as_someone_elses(self):
        for url in ("/application-status/?view=detail&id=999999", "/application-status/?view=detail", "/application-status/?view=detail&id=abc"):
            self.assertIn(f'<p class="error" role="alert">{ACCESS}</p>', self.html(self.c, url, 403))
        self.assertEqual(self.c.get("/application-status/?view=download&id=999999&format=hwpx").status_code, 403)   # 남의 신청과 같은 응답
        self.assertEqual(self.c.get("/application-status/?view=detail&id=999999").status_code, 403)

    def test_staff_sees_all_but_cannot_edit_others_form(self):
        app = self.build("submitted")
        mine = self.new_draft(self.other, project="다른 회원의 과제", project_no="PJ-OTHER")
        html = self.html(self.s, "/application-status/")
        self.assertIn("시험용 가상 과제", html)
        self.assertIn("다른 회원의 과제", html)
        self.assertIn("<strong>2</strong>건 · 관리자 전체 신청 목록", html)
        detail = self.html(self.s, f"/application-status/?view=detail&id={app.pk}")
        self.assertIn(" / 처리 버전 2", detail)
        self.assertIn("<p>작성 양식: 기존 2027년 상반기 신청서 (버전 1)</p>", detail)
        self.assertIn("제출본 1 내용 보기(관리자)", detail)
        self.assertEqual(self.s.get(f"/application-status/?view=download&id={app.pk}&format=hwpx").status_code, 200)
        # 담당자도 남의 신청서를 작성 화면에서 고칠 수는 없다
        self.assertIn("수정할 수 없는 신청입니다.", self.html(self.s, f"/application/?view=apply&id={app.pk}", 403))   # 권한 없음은 403(2026-11-27: 200이었다)
        response = self.ajax(self.s, "/application/", {**form(), "id": str(app.pk), "version": str(app.version)})
        self.assertEqual(response.json()["data"]["message"], "작성 중·제출 완료·수정 중·보완 요청 상태의 본인 신청만 수정할 수 있습니다.")
        # 마이페이지는 담당자도 본인 것만
        self.assertNotIn("다른 회원의 과제", self.html(self.s, "/my-page/"))
        self.assertTrue(mine.pk)

    def test_member_does_not_see_staff_only_parts(self):
        app = self.build("submitted")
        self.act(self.staff, "staff", app, alloc_nodes="4")
        app = self.move(app, "needs_revision", memo="내부 메모 내용", note="신청인에게 보이는 말")
        html = self.html(self.c, f"/application-status/?view=detail&id={app.pk}")
        self.assertNotIn("처리 버전", html)
        self.assertNotIn("작성 양식:", html)
        self.assertNotIn("내부 메모 내용", html)
        self.assertNotIn("담당자 확정 값 변경", html)
        self.assertNotIn("내용 보기(관리자)", html)
        self.assertNotIn("가상 담당자", html)
        self.assertIn(" / 센터 담당자 / 사유: 기타<br />\n신청인에게 보이는 말", html)
        self.assertIn("신청인에게 보이는 말", html)
        staff_html = self.html(self.s, f"/application-status/?view=detail&id={app.pk}")
        self.assertIn("내부 메모 내용", staff_html)
        self.assertIn("담당자 확정 값 변경: 배정 승인량(노드)", staff_html)
        self.assertIn(" / 가상 담당자 / ", staff_html)


class DownloadTests(ViewCase):
    def test_document_download_headers(self):
        app = self.new_draft()
        response = self.c.get(f"/application-status/?view=download&id={app.pk}&format=hwpx")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/octet-stream")
        self.assertEqual(response["X-Content-Type-Options"], "nosniff")
        self.assertEqual(response["Content-Disposition"], f"attachment; filename*=UTF-8''application-{app.pk}-v1.hwpx")
        self.assertIn("no-store", response["Cache-Control"])
        data = body(response)
        self.assertEqual(response["Content-Length"], str(len(data)))
        self.assertEqual(zipfile.ZipFile(io.BytesIO(data)).read("mimetype"), b"application/hwp+zip")

    def test_download_needs_no_token_in_address_and_ignores_old_one(self):
        """F12: 주소에 확인값이 없다. 옛 주소의 _wpnonce가 붙어 와도 본다(권한은 로그인 + 소유자)."""
        app = self.new_draft()
        html = self.html(self.c, f"/application-status/?view=detail&id={app.pk}")
        self.assertNotIn("_wpnonce", html)
        self.assertNotRegex(html, r'(href|action)="[^"]*nonce', "주소에 확인값이 없다(머리의 CSP nonce는 다른 것이다)")
        self.assertEqual(self.c.get(f"/application-status/?view=download&id={app.pk}&format=hwpx&_wpnonce=abc").status_code, 200)

    def test_attachment_download_only_after_clean_scan(self):
        app = self.build("submitted")
        entry = app.files[0]
        url = f"/application-status/?view=download&id={app.pk}&file={entry['token']}"
        for client in (self.c, self.s):  # 담당자도 같은 제한
            response = client.get(url)
            self.assertEqual(response.status_code, 400)
            self.assertContains(response, "첨부파일 안전성 검사 완료 전에는 다운로드할 수 없습니다.", status_code=400)
        html = self.html(self.c, f"/application-status/?view=detail&id={app.pk}")
        self.assertIn(" / 신청서 / 검사 대기", html)
        self.mark_clean(app)
        for client in (self.c, self.s):
            response = client.get(url)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(body(response), PDF)
            self.assertEqual(response["Content-Disposition"], "attachment; filename*=UTF-8''signed.pdf")
            self.assertEqual(response["Content-Type"], "application/octet-stream")
        self.assertIn("검사 통과", self.html(self.c, f"/application-status/?view=detail&id={app.pk}"))

    def test_attachment_token_must_belong_to_that_application(self):
        app = self.build("submitted")
        mine = self.build("submitted", user=self.other, project_no="PJ-2")
        Scan.objects.all().update(state="clean")
        token = app.files[0]["token"]
        for url in (f"/application-status/?view=download&id={mine.pk}&file={token}",
                    f"/application-status/?view=download&id={mine.pk}&file={'0' * 40}",
                    f"/application-status/?view=download&id={mine.pk}&file=",
                    f"/application-status/?view=download&id={mine.pk}"):
            response = self.o.get(url)
            self.assertEqual(response.status_code, 400)
            self.assertIn("첨부파일 접근 오류", response.content.decode())

    def test_purged_application(self):
        app = self.build("selected")
        Application.objects.filter(pk=app.pk).update(data={"_template_id": 1, "_purged": True, "_round": "base"}, files=[])
        self.assertContains(self.c.get(f"/application-status/?view=download&id={app.pk}&format=hwpx"),
                            "보관 완료 신청은 내려받을 수 없습니다.", status_code=400)
        html = self.html(self.c, f"/application-status/?view=detail&id={app.pk}")
        self.assertIn(f"<h2>보관 완료 신청 · {app.receipt}</h2>", html)
        self.assertNotIn("view=download", html)
        self.assertIn("수정할 수 없는 신청입니다.", self.html(self.c, f"/application/?view=apply&id={app.pk}"))
        response = self.c.post("/application/preview/", {**form(), "application_id": str(app.pk)})
        self.assertEqual(response.json(), {"message": "보관 완료 신청은 미리 볼 수 없습니다."})


class ApplyScreenTests(ViewCase):
    def test_new_form_markup(self):
        html = self.html(self.c, "/application/")
        self.assertNotIn("시험 운영 안내", html)  # 글 내용 점검 20번(2026-11-25): 첫 안내 상자 삭제
        self.assertNotIn("공개 기준은 기본 100노드 이내입니다", html)  # 2026-11-26 사이트 보완 4번
        self.assertNotIn("hpc-mock-banner", html)  # 2026-11-26 UI 다듬기 1번(P026): 본문 시험운영 경고는 맨 위·맨 아래 고지만 남김
        self.assertNotIn("모의 신청", html)
        for piece in (
            "<title>이용신청 - 슈퍼컴퓨팅센터</title>", 'page-id-13 ', '<h1 id="title">이용신청</h1>',
            '<ol class="hpc-block-list steps">', '<div class="portal-service"><p class="notice-box" role="note">접수 회차: ',
            '<form method="post"><input type="hidden" name="csrfmiddlewaretoken"',
            '<input type="hidden" name="op" value="save"><input type="hidden" name="template_id" value="1">',
            '<label class="inline"><input type="radio" name="account_type" value="운영자" required >운영자 — ',
            '<label class="inline"><input type="checkbox" name="domains[]" value="농업기초" >농업기초</label>',
            '<input id="organization" name="organization" type="text" maxlength="100" value="" required>',
            '<input id="email" name="email" type="email" maxlength="120" value="" required>',
            '<div class="hpc-phone-parts" role="group" aria-label="전화번호" style="display:flex;align-items:center;gap:8px;max-width:440px">',
            '<input style="min-width:0;flex:1" id="phone" name="phone_1" type="tel" inputmode="numeric" maxlength="4" pattern="[0-9]{2,4}"',
            '<input style="min-width:0;flex:1" id="phone_3" name="phone_3" type="tel" inputmode="numeric" maxlength="4" pattern="[0-9]{4}"',
            '<input id="project_no" name="project_no" type="text" maxlength="60" value="" >',
            '<textarea id="purpose" name="purpose" maxlength="400" rows="4" required></textarea>',
            "<p>사용기간: 2027. 1. 1. ~ 2027. 6. 30.</p>",
            # 2026-11-26 사이트 보완 4번: 노드·초과 사유 칸의 설명 문구를 지우고, 사유 칸은 노드 칸 바로 아래에
            '<label for="nodes">노드 수</label><input id="nodes" name="nodes" type="number" min="1" max="1000000" value="" required>'
            '<div class="hpc-over-reason"><label for="nodes_over_reason">100노드 초과 사유</label>'
            '<textarea id="nodes_over_reason" name="nodes_over_reason" rows="3" maxlength="500"></textarea></div>',
            '<input id="account1" name="account1" type="text" maxlength="32" pattern="[a-z0-9_]{5,32}" autocapitalize="off" autocomplete="off" spellcheck="false" value="" required>',
            "보유기간: 운영 기준 확정 전 — 자동 삭제 안 함.",
            f'<input id="date" name="date" type="date" value="{timezone.localdate().isoformat()}" required>',
            '<select id="fee" name="fee" required><option value="">', '<option value="paid" >유상사용 신청</option>',
            '<p class="hpc-fee-note" id="fee-note">유상·무상은 신청 희망 구분이며 최종 적용은 심사 결과와 해당 회차 이용조건에 따릅니다.</p>',
            '<fieldset class="usage-rules-consent">', '<input type="checkbox" name="usage_rules" value="1" required >',
            '<div class="hpc-dup-confirm" hidden>', '<a class="hpc-dup-continue" href="#" hidden>기존 신청 이어서 작성</a>',
            "<button>작성 내용 저장</button></form>",
            '<script type="application/json" id="hpc-preview-config">{"ajax":"/application/preview/","nonce":"","id":0,"template":1,"base":"/static/applications/"}</script>',
            '<script type="module" src="/static/applications/live-preview.js"></script>',
            '<script src="/static/applications/portal-flow.js"></script>',
        ):
            self.assertIn(piece, html)
        # 접수는 회차 안에서만 열리므로(P009) 새 신청 양식에는 늘 회차 안내가 붙는다(전에는 회차 없이도 양식이 나왔다)
        self.assertIn('<p class="notice-box" role="note">접수 회차: 가상 상시 회차 · 접수 기간: 2020. 1. 1. 00:00 ~ 2099. 12. 31. 23:59 · '
                      "사용기간: 2027. 1. 1. ~ 2027. 6. 30.</p>", html)

    def test_existing_values_are_filled_and_escaped(self):
        nasty = '"><script>alert(1)</script> \'x\' & <b>'
        app = self.new_draft(project="가상 과제", approver="김 & 이")
        Application.objects.filter(pk=app.pk).update(data={**app.data, "project": nasty, "purpose": "</textarea><script>x</script>",
                                                           "organization": 'A"B'})
        html = self.html(self.c, f"/application/?view=apply&id={app.pk}")
        self.assertNotIn("<script>alert(1)</script>", html)
        self.assertNotIn("</textarea><script>", html)
        self.assertIn(f'name="project" type="text" maxlength="160" value="{escape(nasty)}" required', html)
        self.assertIn('value="A&quot;B"', html)
        self.assertIn('value="김 &amp; 이"', html)
        self.assertIn("&lt;/textarea&gt;&lt;script&gt;x&lt;/script&gt;</textarea>", html)
        self.assertIn(f'<input type="hidden" name="id" value="{app.pk}"><input type="hidden" name="version" value="1">', html)
        self.assertIn('value="공동활용" required  checked=\'checked\'>', html)
        self.assertIn('value="식량"  checked=\'checked\'>', html)
        self.assertIn('name="phone_1" type="tel" inputmode="numeric" maxlength="4" pattern="[0-9]{2,4}" aria-label="전화번호 앞자리" value="010" required', html)
        self.assertIn("<option value=\"free\"  selected='selected'>", html)
        self.assertIn('name="usage_rules" value="1" required  checked=\'checked\'>', html)
        for url in (f"/application-status/?view=detail&id={app.pk}", "/application-status/", "/my-page/"):
            page = self.html(self.c, url)
            self.assertNotIn("<script>alert(1)</script>", page)
            self.assertIn(escape(nasty), page)

    def test_save_then_resave_over_http(self):
        response = self.ajax(self.c, "/application/", form())
        self.assertEqual(response.status_code, 200)
        data = response.json()["data"]
        app = Application.objects.get(pk=data["id"])
        self.assertEqual(data, {"redirect": f"/application-status/?view=detail&id={app.pk}&saved=1&result=save", "id": app.pk,
                                "op": "save", "result": "save", "notice": None})
        self.assertEqual((app.owner_id, app.state), (self.owner.pk, "draft"))
        html = self.html(self.c, data["redirect"])
        self.assertIn('<p class="success" role="status">작성 내용을 저장했습니다. 제출 또는 재제출은 별도로 진행해 주세요.</p>', html)
        # 스크립트 없이 보낸 요청은 이동으로 답한다
        response = self.c.post(f"/application/?view=apply&id={app.pk}", {**form(purpose="고친 목적"), "id": str(app.pk), "version": "1"})
        self.assertEqual((response.status_code, response["Location"]),
                         (302, f"/application-status/?view=detail&id={app.pk}&saved=1&result=save"))
        self.assertEqual(self.fresh(app).data["purpose"], "고친 목적")

    def test_failed_save_without_script_keeps_input(self):
        response = self.c.post("/application/", form(email="틀린 주소", organization='가상 "기관"', **{"domains[]": ["원예"]}))
        self.assertEqual(response.status_code, 400)
        html = response.content.decode()
        self.assertIn('<p class="error" role="alert">이메일 형식을 확인해 주세요.</p>', html)
        self.assertIn('value="가상 &quot;기관&quot;"', html)
        self.assertIn('value="원예"  checked=\'checked\'>', html)
        self.assertIn('name="phone_2" type="tel" inputmode="numeric" maxlength="4" pattern="[0-9]{3,4}" aria-label="전화번호 가운데자리" value="0000"', html)
        self.assertEqual(Application.objects.count(), 0)

    def test_duplicate_warning_shapes(self):
        first = self.new_draft()
        response = self.ajax(self.c, "/application/", form())
        self.assertEqual(response.status_code, 400)
        data = response.json()["data"]
        self.assertEqual((data["duplicate"], data["continue"]), (True, f"/application/?view=apply&id={first.pk}"))
        self.assertTrue(data["message"].startswith("같은 회차·과제·사용 구분(공동활용)으로 작성한 본인 신청이 이미 있습니다"))
        html = self.c.post("/application/", form()).content.decode()
        self.assertIn('<div class="hpc-dup-confirm"><p class="notice-box">', html)
        self.assertIn(f'<a class="hpc-dup-continue" href="/application/?view=apply&amp;id={first.pk}">기존 신청 이어서 작성</a>', html)

    def test_round_notice_and_closed_round(self):
        set_round(notice_url="https://example.org/notice")
        html = self.html(self.c, "/application/")
        self.assertIn('<p class="notice-box" role="note">접수 회차: 2027년 하반기 · 접수 기간: 2020. 1. 1. 00:00 ~ 2099. 12. 31. 23:59 · '
                      "사용기간: 2027. 7. 1. ~ 2027. 12. 31. · <a href=\"https://example.org/notice\" target=\"_blank\" rel=\"noopener\">"
                      "공식 안내(공고) 보기</a></p>", html)
        self.assertIn("<p>사용기간: 2027. 7. 1. ~ 2027. 12. 31.</p>", html)
        draft = self.new_draft()
        set_round(start="2020-01-01 00:00", end="2020-01-31 18:00")
        html = self.html(self.c, "/application/")
        self.assertIn('<p class="notice-box" role="status">지금은 접수 기간이 아닙니다(접수 기간: 2020. 1. 1. 00:00 ~ 2020. 1. 31. 18:00). '
                      "접수 기간에 다시 신청해 주세요.</p>", html)
        self.assertNotIn("<form", html.split('<div class="portal-service">')[1].split("</main>")[0])
        self.assertIn('name="op" value="save"', self.html(self.c, f"/application/?view=apply&id={draft.pk}"), "작성 중 신청은 고칠 수 있다")
        # 회차 설정이 아예 없으면 닫힘이고(P009), 기간을 적을 수 없어 다른 문구를 쓴다
        no_round()
        html = self.html(self.c, "/application/")
        self.assertIn('<p class="notice-box" role="status">지금은 접수 기간이 아닙니다. 접수 기간이 정해지면 다시 신청해 주세요.</p>', html)
        self.assertNotIn("접수 기간: ", html)
        self.assertNotIn("<form", html.split('<div class="portal-service">')[1].split("</main>")[0])
        self.assertEqual(self.c.post("/application/", form(project_no="PJ-77")).status_code, 400)
        self.assertEqual(Application.objects.count(), 1)
        detail = self.html(self.c, f"/application-status/?view=detail&id={draft.pk}")
        self.assertNotIn('name="op" value="submit"', detail)  # 처음 제출도 닫혀 있다
        self.assertIn("지금은 접수 기간이 아닙니다. 접수 기간이 정해지면 다시 신청해 주세요.", detail)

    def test_no_forbidden_names_on_screens(self):
        app = self.build("selected")
        for url in ("/application/", "/application-status/", f"/application-status/?view=detail&id={app.pk}", "/my-page/"):
            html = self.html(self.c, url).lower()
            for word in ("mobaxterm", "moba", "mobatek"):
                self.assertNotIn(word, html)


class DetailScreenTests(ViewCase):
    def test_draft_detail_markup(self):
        app = self.new_draft()
        html = self.html(self.c, f"/application-status/?view=detail&id={app.pk}")
        for piece in (
            "<title>신청현황 - 슈퍼컴퓨팅센터</title>", "page-id-14 ",
            '<p class="hpc-block-paragraph">신청 제목을 선택하면 작성 내용, 내려받을 문서, 제출 파일과 처리 이력을 확인할 수 있습니다.</p>',
            '<div class="portal-service"><p><a href="/application-status/?view=status">',
            "<h2>시험용 가상 과제</h2><p><strong>상태: 작성 중</strong> / 접수번호 미발급</p>",
            f'<div class="actions hpc-doc-downloads"><a href="/application-status/?view=download&amp;id={app.pk}&amp;format=hwpx">HWPX 다운로드</a> ',
            "<p>다운로드만으로는 접수되지 않습니다. 내용을 확인하고 서명·날인 후 다시 첨부하세요. 생성 문서는 서식 호환성 검증용입니다.</p>",
            "<dd>식량, 미생물</dd>", "<dd>무상사용 신청</dd>",
            '<section class="hpc-fee-final"><h3>사용료 구분</h3><p>신청 희망: <strong>무상사용</strong> · 최종 적용: <strong>심사 결과 확정 후 안내</strong></p>',
            f'<p><a href="/application/?view=apply&amp;id={app.pk}">작성 내용 수정</a></p>',
            '<form method="post" enctype="multipart/form-data">',
            '<label for="signed">최종 신청서 (PDF 권장 · HWP·HWPX 가능, 10MB 이하)</label><input id="signed" type="file" name="signed" accept=".hwp,.hwpx,.pdf" data-max-bytes="10485760" required>',
            '<label for="extra">추가파일 (선택, PDF·HWP·HWPX·JPEG, 파일당 10MB 이하)</label>',
            '<p id="extra-help">연구계획서·증빙자료 등 추가로 요구된 자료가 있을 때 첨부하세요. 추가파일은 1개입니다.</p>',
            '<p class="notice-box hpc-notify-target" role="note">알림 받는 곳: <strong>owner@example.org</strong>',
            "<button>최종 신청 제출</button></form>",
            '<details class="hpc-delete"><summary>작성 중 신청 삭제</summary>',
            "<ol><li>", " / 작성 저장 / 가상 회원 / 신청 작성 시작</li></ol>",
        ):
            self.assertIn(piece, html)
        self.assertNotIn("hpc-state-help", html)
        self.assertNotIn("hpc-letter-state", html)

    def test_submit_form_has_no_letter_fields(self):
        """P030: 제출 양식은 최종 신청서와 추가파일(선택)만 받는다. 공문 첨부·발송 정보·문서번호 칸과 그 화면 검사는 없다."""
        import re

        for kind in ("공동활용", "운영자"):
            app = self.new_draft(account_type=kind, project_no="PJ-" + kind)
            html = self.html(self.c, f"/application-status/?view=detail&id={app.pk}")
            form = html[html.index('<form method="post" enctype="multipart/form-data">'):]
            form = form[:form.index("</form>")]
            self.assertEqual(re.findall(r'<input[^>]*type="file"[^>]*name="([^"]+)"', form), ["signed", "extra"])
            for gone in ("official", "공문", "data-letter-required"):
                self.assertNotIn(gone, form)
        from django.contrib.staticfiles import finders

        script = open(finders.find("applications/portal-flow.js"), encoding="utf-8").read()
        for gone in ("letterRequired", "official"):
            self.assertNotIn(gone, script)

    def test_states_show_their_notices(self):
        submitted = self.build("submitted")
        html = self.html(self.c, f"/application-status/?view=detail&id={submitted.pk}")
        self.assertIn('<p class="hpc-state-help" role="note">제출 완료: 신청서를 사이트에 올린 단계입니다. 아직 담당자가 확인하지 않았습니다(접수 확인 전).</p>', html)
        self.assertNotIn("hpc-letter-state", html, "신청인 화면에는 공문 상태 줄이 없다(P030)")
        self.assertNotIn("공문", html[html.index('<div class="portal-service">'):html.index("</main>")], "제출한 신청인 화면에 공문 문구가 남지 않는다")
        self.assertIn('<h3 id="edit-application">', html)
        self.assertIn("<button>신청 수정 시작</button></form>", html)
        self.assertIn('<section class="hpc-versions"><h3>제출본 기록</h3><ol><li>제출본 1 · ', html)
        self.assertIn(" · 처음 제출</li>", html)
        self.assertNotIn("다운로드만으로는 접수되지 않습니다.", html)
        revision = self.move(self.build("received", project_no="PJ-2"), "needs_revision", reason="서명·날인 누락", revision_due="2099-12-31")
        html = self.html(self.c, f"/application-status/?view=detail&id={revision.pk}")
        self.assertIn('<p class="application-decision"><strong>최근 처리: 보완 요청</strong><br>사유: 서명·날인 누락<br />\n가상 사유</p>', html)
        self.assertIn('<p class="hpc-revision-note">보완 제출 기한: 2099-12-31 다시 제출하면 「접수 확인」 단계로 돌아갑니다(심사 단계를 처음으로 되돌리지 않음).</p>', html)
        self.assertIn(f'<a class="button" href="/application/?view=apply&amp;id={revision.pk}">보완하기</a>', html)
        selected = self.build("selected", project_no="PJ-3")
        self.act(self.staff, "staff", selected, alloc_nodes="4", issued_account="hpc_user1", fee_final="paid")
        html = self.html(self.c, f"/application-status/?view=detail&id={selected.pk}")
        self.assertIn('<aside class="notice-box hpc-next-steps" role="note"><strong>선정 뒤 다음 단계</strong>', html)
        self.assertIn("최종 적용: <strong>유상사용</strong>", html)
        self.assertIn("<dd>4 노드 · 디스크 미정 (신청한 예상 사용량과 별개)</dd><dt>발급 계정명</dt><dd>hpc_user1</dd>", html)
        self.assertIn('<details class="hpc-correction-request"><summary>결과 정정 요청</summary>', html)
        self.assertIn("정정 요청 기간: 제한 없음.", html)
        self.act(self.owner, "correction_request", selected, correction_reason="가상 정정 사유")
        html = self.html(self.c, f"/application-status/?view=detail&id={selected.pk}")
        self.assertIn('<p class="notice-box hpc-correction-pending">처리를 기다리는 정정 요청이 있습니다(신청인 · ', html)
        self.assertNotIn('name="op" value="correction_request"', html)
        requested = self.build("withdraw_requested", project_no="PJ-4")
        html = self.html(self.c, f"/application-status/?view=detail&id={requested.pk}")
        self.assertIn('<aside class="notice-box hpc-withdraw-pending" role="status"><strong>철회 요청을 받았습니다.</strong>', html)
        self.act(self.staff, "transition", requested, next="received", note="계속 진행합니다")
        html = self.html(self.c, f"/application-status/?view=detail&id={requested.pk}")
        self.assertIn('<p class="application-decision"><strong>최근 처리: 철회 요청 반려</strong><br>철회 요청 반려 · 이전 단계로 돌아감<br />\n계속 진행합니다</p>', html)
        self.assertIn(" / 철회 요청 반려 / 센터 담당자 / 철회 요청 반려 · 이전 단계로 돌아감", html)

    def test_result_messages(self):
        app = self.new_draft()
        for kind, message in (
            ("submit", "신청을 제출했습니다(제출 완료). 「제출 완료」는 담당자가 확인하기 전 단계이며"),
            ("withdraw_request", "철회를 요청했습니다. 담당자가 확인하면 「철회」로 바뀝니다. 요청하는 동안에는 신청을 고칠 수 없습니다."),
            ("cancel_amend", "수정을 취소하고 이전 제출본으로 복원했습니다."),
            ("correction_request", "결과 정정을 요청했습니다. 사이트 관리자가 승인하면 결과가 바뀌고 안내 메일이 갑니다."),
            ("nope", "저장했습니다."),
        ):
            html = self.html(self.c, f"/application-status/?view=detail&id={app.pk}&saved=1&result={kind}")
            self.assertIn(f'<p class="success" role="status">{message}', html)
        html = self.html(self.c, "/application-status/?view=status&saved=1&result=delete")
        self.assertIn('<p class="success" role="status">작성 중인 신청을 삭제했습니다.</p>', html)
        html = self.html(self.c, f"/application/?view=apply&id={app.pk}&saved=1&result=reopen")
        self.assertIn('<p class="success" role="status">신청 내용을 수정할 수 있습니다.</p>', html)

    def test_post_error_without_script_renders_detail_with_error(self):
        app = self.new_draft()
        response = self.c.post(f"/application-status/?view=detail&id={app.pk}", self.op(app, "delete"))
        self.assertEqual(response.status_code, 400)
        html = response.content.decode()
        self.assertIn('<p class="error" role="alert">삭제 확인란에 체크해 주세요. 삭제하면 되돌릴 수 없습니다.</p>', html)
        self.assertIn("<h2>시험용 가상 과제</h2>", html)
        response = self.c.post(f"/application-status/?view=detail&id={app.pk}", self.op(app, "delete", confirm_delete="1"))
        self.assertEqual((response.status_code, response["Location"]), (302, "/application-status/?view=status&saved=1&result=delete"))


class ListingTests(ViewCase):
    def make_many(self, count):
        apps = []
        for n in range(count):
            apps.append(self.new_draft(project=f"가상 과제 {n:02d}", project_no=f"PJ-{n:02d}"))
        return apps

    def test_empty_list(self):
        html = self.html(self.c, "/application-status/")
        self.assertIn('<p class="list-count">총 <strong>0</strong>건 · 본인 신청 목록</p>', html)
        self.assertIn('<td colspan="6" class="empty-state">', html)
        self.assertIn('<form class="portal-search" method="get"><label for="portal-q">', html)
        self.assertNotIn('<nav class="pagination"', html)
        self.assertNotIn('name="page_id"', html)

    def test_rows_and_edit_column(self):
        draft = self.new_draft(nodes="128", nodes_over_reason="가상 초과 사유")
        submitted = self.build("submitted", project_no="PJ-2")
        review = self.build("review", project_no="PJ-3")
        withdrawn = self.build("withdrawn", project_no="PJ-4")
        html = self.html(self.c, "/application-status/")
        today = timezone.localdate().isoformat()
        self.assertIn(f'<tr><td>작성 중 #{draft.pk}</td><td class="title-cell"><a href="/application-status/?view=detail&amp;id={draft.pk}">'
                      '시험용 가상 과제</a> <span class="status-badge hpc-over-badge">초과 요청</span></td><td>홍길동</td><td>'
                      f'<span class="status-badge state-draft">작성 중</span></td><td>{today}</td><td><a class="button secondary" '
                      f'href="/application/?view=apply&amp;id={draft.pk}">수정</a></td></tr>', html)
        self.assertIn(f'<td>{submitted.receipt}</td>', html)
        self.assertIn(f'<a class="button secondary" href="/application-status/?view=detail&amp;id={submitted.pk}#edit-application">수정</a>', html)
        self.assertIn('<span class="status-badge state-review">전문가 검토</span>', html)
        self.assertIn('<a href="/qna/">변경 문의</a>', html)
        self.assertIn('<p class="application-decision"><strong>최근 처리: 철회</strong><br>신청인 철회</p>', html)
        self.assertRegex(html, r'state-withdrawn">철회</span></td><td>[0-9-]+</td><td>—</td></tr>')
        self.assertIn("<strong>4</strong>건", html)
        self.assertTrue(html.index(f"id={withdrawn.pk}") < html.index(f"id={review.pk}") < html.index(f"id={draft.pk}"), "최근 것부터")
        # 담당자가 볼 때: 남의 신청의 수정 칸은 —, 같은 과제 다른 신청인 표시
        self.new_draft(self.other, project_no="PJ-2")
        staff_html = self.html(self.s, "/application-status/")
        self.assertIn('<span class="status-badge hpc-dup-badge">확인 필요 · 같은 과제 다른 신청인 1건</span>', staff_html)
        self.assertNotIn("hpc-dup-badge", self.html(self.c, "/application-status/"))
        self.assertNotIn('class="button secondary"', staff_html)

    def test_state_filter_and_search(self):
        self.new_draft(project="벼 유전체 분석", project_no="PJ-RICE")
        submitted = self.build("submitted", project="토마토 병해 예측", project_no="PJ-TOMATO")
        html = self.html(self.c, "/application-status/?state=submitted")
        self.assertIn("토마토 병해 예측", html)
        self.assertNotIn("벼 유전체 분석", html)
        self.assertIn("<option value=\"submitted\"  selected='selected'>제출 완료</option>", html)
        self.assertEqual(html.count("<option value="), 12, "전체 + 상태 11개")
        html = self.html(self.c, "/application-status/?q=" + quote("유전체"))
        self.assertIn("벼 유전체 분석", html)
        self.assertNotIn("토마토 병해 예측", html)
        self.assertIn('name="q" maxlength="100" placeholder="', html)
        self.assertIn('value="유전체">', html)
        html = self.html(self.c, "/application-status/?q=" + submitted.receipt.lower())
        self.assertIn("토마토 병해 예측", html, "접수번호로도 찾는다(대소문자 무시)")
        self.assertIn("<strong>0</strong>건", self.html(self.c, "/application-status/?state=selected"))
        self.assertIn("<strong>2</strong>건", self.html(self.c, "/application-status/?state=nope"), "모르는 상태 값은 무시한다")
        self.assertIn('value="&quot;&gt;x">', self.html(self.c, "/application-status/?q=" + quote('"><script>x')))

    def test_pagination(self):
        self.make_many(23)
        first = self.html(self.c, "/application-status/")
        self.assertEqual(first.count('<td class="title-cell">'), 10)
        self.assertIn("가상 과제 22", first)
        self.assertNotIn("가상 과제 12", first)
        self.assertIn('<nav class="pagination" aria-label="', first)
        self.assertIn('<a aria-current="page" href="/application-status/?list_page=1">1</a><a  href="/application-status/?list_page=2">2</a>'
                      '<a  href="/application-status/?list_page=3">3</a>', first)
        third = self.html(self.c, "/application-status/?list_page=3&state=draft")
        self.assertEqual(third.count('<td class="title-cell">'), 3)
        self.assertIn('href="/application-status/?list_page=2&amp;state=draft"', third)
        self.assertEqual(self.html(self.c, "/application-status/?list_page=99").count('<td class="title-cell">'), 3, "범위를 넘으면 마지막 쪽")
        self.assertEqual(self.html(self.c, "/application-status/?list_page=0").count('<td class="title-cell">'), 10)
        self.assertEqual(self.html(self.c, "/application-status/?list_page=abc").count('<td class="title-cell">'), 10)

    def test_my_page_shows_own_list_with_search_and_pages(self):
        self.make_many(12)
        self.new_draft(self.other, project="다른 회원의 과제", project_no="PJ-OTHER")
        html = self.html(self.c, "/my-page/")
        self.assertIn('<p class="notice-box">본인 신청은 제출 완료 단계까지 직접 수정할 수 있습니다.', html)
        self.assertIn('<form class="portal-search" method="get">', html)
        self.assertIn('<p class="list-count">총 <strong>12</strong>건 · 본인 신청 목록</p>', html)
        self.assertEqual(html.count('<td class="title-cell">'), 10)
        self.assertIn('href="/my-page/?list_page=2"', html)
        self.assertNotIn("다른 회원의 과제", html)
        second = self.html(self.c, "/my-page/?list_page=2")
        self.assertEqual(second.count('<td class="title-cell">'), 2)
        self.assertIn("<strong>1</strong>건", self.html(self.c, "/my-page/?q=" + quote("과제 07")))


class PreviewTests(ViewCase):
    """실시간 출력물 미리보기: 신청 작성 화면이 쓴다(lab.php hpc_apply_view → hpc_live_preview_ui)."""

    def text(self, response):
        return zipfile.ZipFile(io.BytesIO(response.content)).read("Preview/PrvText.txt").decode()

    def test_unsaved_input_is_filled_without_saving(self):
        response = self.c.post("/application/preview/", {**form(purpose="미리보기 목적"), "application_id": "0"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual((response["Content-Type"], response["X-Content-Type-Options"]), ("application/octet-stream", "nosniff"))
        text = self.text(response)
        for piece in ("미리보기 목적", "가상대학교 / 시험학과", "010-0000-0000", "2 노드", "■식량", "■ 공동활용", "2026 년 11 월 23 일",
                      "■ 무상사용 신청", "2027. 1. 1. ~ 2027. 6. 30."):
            self.assertIn(piece, text)
        self.assertEqual(Application.objects.count(), 0)
        import os

        self.assertEqual(os.listdir(os.path.join(self.private, "preview")), [], "임시 파일은 바로 지운다")

    def test_partial_input_is_accepted(self):
        response = self.c.post("/application/preview/", {"template_id": "1", "organization": "가상대학교", "phone_1": "010"})
        self.assertEqual(response.status_code, 200)
        text = self.text(response)
        self.assertIn("가상대학교 / ", text)
        self.assertIn("010--", text)
        today = timezone.localdate()
        self.assertIn(f"{today.year} 년 {today.month} 월 {today.day} 일", text, "작성일이 비면 오늘")
        self.assertIn("□ 유상사용 신청    □ 무상사용 신청", text)

    def test_format_errors(self):
        for over, message in (
            ({"template_id": "2"}, "양식이 변경되었습니다. 작성 화면을 다시 열어 주세요."),
            ({"email": "틀림"}, "이메일: 이메일을 확인해 주세요."),
            ({"nodes": "0"}, "노드 수: 1~1000000 범위의 정수를 입력하세요."),
            ({"nodes": "101"}, "100노드를 넘게 요청하려면 「100노드 초과 사유」를 적어 주세요. 초과 요청은 자동 승인되지 않고 담당자가 따로 확인합니다."),
            ({"account1": "AB"}, "희망 계정명 1안: 희망 계정명은 영문 소문자·숫자·밑줄(_)만 써서 5자 이상으로 입력해 주세요."),
            ({"account2": "tester01"}, "희망 계정명 2안은 1안과 다르게 입력해 주세요."),
            ({"date": "2026-13-01"}, "작성일: 날짜를 확인해 주세요."),
            ({"fee": "half"}, "사용료 구분: 선택지를 확인해 주세요."),
            ({"domains[]": ["없는 분야"]}, "업무분야: 허용되지 않는 선택입니다."),
            ({"organization": "가" * 201}, "소속기관: 글자 수를 줄여 주세요."),
            ({"method": "가" * 1500, "purpose": "가" * 1500, "programs": "가" * 200, "project": "가" * 200, "organization": "가" * 200,
              "department": "가" * 200, "position": "가" * 200, "name": "가" * 200, "approver": "가" * 200,
              "nodes_over_reason": "가" * 500, "nodes": "200", "signer": "가" * 200, "phone": "가" * 200, "project_no": "가" * 200,
              "email": "a@example.org" + "", "extra_a": ""}, None),
        ):
            with self.subTest(over=list(over)):
                response = self.c.post("/application/preview/", form(**over))
                if message is None:
                    self.assertEqual(response.status_code, 200)
                else:
                    self.assertEqual((response.status_code, response.json()), (400, {"message": message}))

    def test_rate_limit_per_member(self):
        RateBucket.objects.all().delete()
        with self.settings():
            import time
            from unittest import mock

            frozen = (int(time.time()) // 60) * 60 + 30  # 분 경계에 걸치지 않게 창 한가운데에 멈춘다
            with mock.patch("accounts.limits.time.time", return_value=frozen):
                codes = [self.c.post("/application/preview/", form()).status_code for _ in range(21)]
                self.assertEqual(codes, [200] * 20 + [429])
                response = self.c.post("/application/preview/", form())
                self.assertEqual((response.status_code, response.json()), (429, {"message": "미리보기 요청이 많습니다. 잠시 뒤 다시 시도해 주세요."}))
                self.assertEqual(self.o.post("/application/preview/", form()).status_code, 200, "회원마다 따로 센다")
            with mock.patch("accounts.limits.time.time", return_value=frozen + 60):
                self.assertEqual(self.c.post("/application/preview/", form()).status_code, 200, "다음 분에는 다시 된다")

    def test_static_files_for_preview_exist(self):
        from django.contrib.staticfiles import finders

        for name in ("applications/live-preview.js", "applications/live-preview.css", "applications/vendor/core/rhwp.js",
                     "applications/vendor/core/rhwp_bg.wasm", "applications/portal-flow.js", "applications/portal-flow.css"):
            self.assertTrue(finders.find(name), name)


class LegacyAddressTests(ViewCase):
    """옛 단독 화면 주소는 새 화면으로 넘긴다(화면은 옮기지 않는다)."""

    def test_redirects(self):
        for old, new in (
            ("/?hpc_lab=1", "/application-status/"),
            ("/?hpc_lab=1&view=status", "/application-status/?view=status"),
            ("/?hpc_lab=1&view=apply", "/application/?view=apply"),
            ("/?hpc_lab=1&view=apply&id=7", "/application/?view=apply&id=7"),
            ("/?hpc_lab=1&view=detail&id=7", "/application-status/?view=detail&id=7"),
            ("/?hpc_lab=1&view=download&id=7&format=pdf&_wpnonce=abc123", "/application-status/?view=download&id=7&format=pdf"),
        ):
            for client in (Client(), self.c):
                response = client.get(old)
                self.assertEqual((response.status_code, response["Location"]), (301, new), old)

    def test_other_legacy_views_and_posts_are_left_alone(self):
        self.assertEqual(self.c.get("/?hpc_lab=1&view=board").status_code, 200)  # 옛 게시판 주소는 M6
        self.assertEqual(self.c.get("/").status_code, 200)
        before = Application.objects.count()
        self.c.post("/?hpc_lab=1&view=apply", form())
        self.assertEqual(Application.objects.count(), before, "옛 주소로 온 POST는 처리하지 않는다")


class JsonShapeTests(ViewCase):
    def test_error_shape(self):
        response = self.ajax(self.c, "/application/", form(email="x"))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(json.loads(response.content), {"success": False, "data": {"message": "이메일 형식을 확인해 주세요."}})
        self.assertIn("no-store", response["Cache-Control"])
