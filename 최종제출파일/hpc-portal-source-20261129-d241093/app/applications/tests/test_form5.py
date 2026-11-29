"""신청서 양식 판 2([별지 제5호 서식] 초고성능컴퓨터 사용자 계정 신청서, 결정 P018)와 양식의 판 나누기.

- 새 신청은 지금 쓰는 판(판 2)으로 저장되고, 이미 있는 신청은 처음 저장한 판을 그대로 쓴다(판 1의 조회·수정·문서 출력이 깨지지 않는다).
- 판 2: 사용 기간을 신청인이 적되 접수 회차의 사용 기간을 넘지 못한다. 사용료 희망은 받지 않는다. 개인정보취급·보안 서약은 동의/미동의.
- 문서: 계정 구분은 항목마다 한 줄, DISK 단위(GB·TB), 동의 표시, 2쪽 안내문(제18조·제21조)은 양식 그대로.
"""
import io
import os
import zipfile

from django.conf import settings
from django.test import Client
from lxml import etree

from accounts.errors import Refused
from applications import documents, formtpl, hwpx, service
from applications.models import Application, ApplicationTemplate

from .base import AppTestCase, form

NS = hwpx.NS


def form5(**over):
    """판 2의 검사를 통과하는 입력(가상 자료)."""
    data = {
        "op": "save", "template_id": "2", "account_type": "공동활용", "organization": "가상대학교", "department": "시험학과",
        "position": "연구원", "name": "홍길동", "email": "tester@example.org", "phone_1": "010", "phone_2": "0000", "phone_3": "0000",
        "domains[]": ["식량", "미생물"], "project": "판 2 가상 과제", "project_no": "", "purpose": "양식 판 2 시험입니다.",
        "method": "첫째 줄\n둘째 줄", "period_start": "2027-02-01", "period_end": "2027-05-31", "nodes": "2", "disk": "3", "disk_unit": "TB",
        "programs": "Python, R, bwa", "account1": "tester01", "account2": "tester02", "privacy": "1", "security": "1",
        "date": "2026-11-25", "approver": "김부서", "usage_rules": "1", "confirm_duplicate": "1",
    }
    data.update(over)
    return {k: v for k, v in data.items() if v is not None}


def cell_lines(path, table, row, col):
    with zipfile.ZipFile(path) as z:
        dom = etree.fromstring(z.read("Contents/section0.xml"))
    cell = dom.xpath("//hp:tbl", namespaces=NS)[table].xpath(
        './hp:tr/hp:tc[hp:cellAddr[@rowAddr="%d" and @colAddr="%d"]]' % (row, col), namespaces=NS)[0]
    return ["".join(p.itertext()) for p in cell.xpath("./hp:subList/hp:p", namespaces=NS)]


def all_text(path):
    with zipfile.ZipFile(path) as z:
        dom = etree.fromstring(z.read("Contents/section0.xml"))
    return "\n".join("".join(t.itertext()) for t in dom.xpath("//hp:t", namespaces=NS))


class Form5Case(AppTestCase):
    def setUp(self):
        super().setUp()
        formtpl.activate(formtpl.FORM5_ID)

    def save(self, user=None, **over):
        result = service.process(user or self.owner, form5(**over), {})
        return Application.objects.get(pk=result["id"])

    def refused(self, **over):
        with self.assertRaises(Refused) as caught:
            service.process(self.owner, form5(**over), {})
        return caught.exception.message


class BuiltinTests(AppTestCase):
    def test_two_builtin_versions_and_files(self):
        rows = {t.pk: t for t in ApplicationTemplate.objects.all()}
        self.assertEqual(sorted(rows), [1, 2])
        self.assertEqual((rows[1].engine, rows[2].engine), ("legacy", "mapped"))
        self.assertEqual((rows[1].state, rows[2].state), ("published", "published"))
        for row in rows.values():
            self.assertTrue(os.path.isfile(formtpl.file_path(row)))
            self.assertTrue(formtpl.tested(row))
        self.assertEqual(rows[1].sha256, documents.TEMPLATE_SHA)
        # 판 2 파일은 판 1에서 만든 것: 머리 문구가 바뀌고 사용료 줄이 없다. 표는 그대로다.
        text = all_text(formtpl.file_path(rows[2]))
        self.assertTrue(text.strip().startswith("[별지 제5호 서식]"), text[:40])
        self.assertNotIn("사용료", text)
        self.assertNotIn("붙임", text)
        self.assertIn("초고성능컴퓨터 사용자 계정 신청서", text)
        self.assertIn("8. 관리자는 제18조제1항의 의무를 다하지 않은 사용자 및 장애를 초래한 사용자에게", text)

    def test_only_one_active_and_switching(self):
        formtpl.activate(2)
        self.assertEqual(list(ApplicationTemplate.objects.filter(is_active=True).values_list("pk", flat=True)), [2])
        self.assertEqual(formtpl.active_id(), 2)
        formtpl.activate(1)
        self.assertEqual(list(ApplicationTemplate.objects.filter(is_active=True).values_list("pk", flat=True)), [1])

    def test_tampered_file_is_refused(self):
        row = formtpl.get(2)
        row.sha256 = "0" * 64
        with self.assertRaises(Refused):
            formtpl.file_path(row)
        row.source = "private:../../etc/passwd"
        with self.assertRaises(Refused):
            formtpl.file_path(row)


class SaveTests(Form5Case):
    def test_new_application_uses_version_2(self):
        app = self.save()
        d = app.data
        self.assertEqual(d["_template_id"], 2)
        self.assertNotIn("fee", d)
        self.assertEqual((d["period_start"], d["period_end"], d["disk"], d["disk_unit"], d["nodes"]), ("2027-02-01", "2027-05-31", 3, "TB", 2))
        self.assertEqual((d["privacy"], d["security"], d["domains"], d["project_no"]), (True, True, ["식량", "미생물"], ""))
        self.assertEqual(d["_usage_rules_version"], "2026-11-25-v2")
        self.assertTrue(app.project_key)

    def test_old_form_is_refused_for_a_new_application(self):
        with self.assertRaises(Refused):
            service.process(self.owner, form(confirm_duplicate="1"), {})  # 판 1 입력(template_id=1)

    def test_period_must_stay_inside_the_round(self):
        self.assertIn("접수 회차의 사용 기간(2027. 1. 1. ~ 2027. 6. 30.)", self.refused(period_end="2027-07-01"))
        self.assertIn("접수 회차의 사용 기간", self.refused(period_start="2026-12-31"))
        self.assertIn("종료일은 시작일과 같거나", self.refused(period_start="2027-05-01", period_end="2027-04-30"))
        self.assertIn("시작일과 종료일", self.refused(period_end=""))
        self.assertIn("날짜를 확인", self.refused(period_start="2027-02-30"))
        whole = self.save(period_start="2027-01-01", period_end="2027-06-30", project="경계 과제")
        self.assertEqual(whole.data["period_end"], "2027-06-30")

    def test_consent_needs_agree_on_both(self):
        for over in ({"privacy": "0"}, {"security": "0"}, {"privacy": None}, {"security": ""}):
            self.assertIn("모두 「동의」해야", self.refused(**over), over)

    def test_field_rules(self):
        self.assertIn("하나를 선택", self.refused(account_type="관리자"))
        self.assertIn("하나 이상 선택", self.refused(**{"domains[]": ["없는분야"]}))
        self.assertIn("1 이상의 정수", self.refused(disk="0"))
        self.assertIn("1 이상의 정수", self.refused(nodes="1.5"))
        self.assertIn("초과 사유", self.refused(nodes="101"))
        self.assertTrue(self.refused(account1="Bad!"))
        self.assertTrue(self.refused(account2="tester01"))
        self.assertTrue(self.refused(email="not-an-email"))
        self.assertIn("입력해 주세요", self.refused(approver=""))
        self.assertEqual(self.save(disk_unit="PB", project="단위 과제").data["disk_unit"], "GB")  # 모르는 단위는 첫 단위로
        self.assertEqual(self.save(project_no="PJ-9", project="번호 과제").data["project_no"], "PJ-9")
        over = self.save(nodes="150", nodes_over_reason="대규모 유전체 조립", project="초과 과제")
        self.assertEqual(over.data["nodes_over_reason"], "대규모 유전체 조립")

    def test_old_application_keeps_its_version(self):
        formtpl.activate(1)
        old = Application.objects.get(pk=service.process(self.owner, form(confirm_duplicate="1"), {})["id"])
        formtpl.activate(2)
        self.act(self.owner, "save", old, **{k: v for k, v in form(confirm_duplicate="1", purpose="고친 목적").items() if k != "op"})
        old = self.fresh(old)
        self.assertEqual((old.data["_template_id"], old.data["purpose"], old.data["fee"]), (1, "고친 목적", "free"))
        path = documents.document(old, "hwpx")
        text = all_text(path)
        self.assertIn("사용료 부과 여부", text)   # 판 1 문서 그대로
        self.assertIn("붙임", text)
        new = self.save()
        self.assertEqual(new.data["_template_id"], 2)
        self.assertNotEqual(os.path.dirname(path), os.path.dirname(documents.document(new, "hwpx")))


class DocumentTests(Form5Case):
    def test_filled_document(self):
        app = self.save(account_type="전용", project_no="PJ-77")
        path = documents.document(app, "hwpx")
        self.assertEqual(cell_lines(path, 0, 1, 2), [
            " □ 운영자 (센터 및 시스템 운영관련 용역 업체 소속 직원)",
            " ■ 전용(농촌진흥청과 그 소속기관 및 도, 특별자치도 도농업기술원)",
            " □ 공동활용(농진청 외 정부ㆍ공공기관, 대학에서 농업 및 생명ㆍ보건분야 등)"])   # 항목마다 한 문단
        self.assertEqual(cell_lines(path, 0, 2, 2), ["가상대학교 / 시험학과"])
        self.assertEqual([cell_lines(path, 0, 5, c) for c in (0, 2, 4, 8)], [["연구원"], ["홍길동"], ["tester@example.org"], ["010-0000-0000"]])
        self.assertEqual(cell_lines(path, 0, 6, 2), ["□농업기초  ■식량  □원예  □축산  □식물", "□동물  ■미생물  □보건  □의료  □기타"])
        self.assertEqual(cell_lines(path, 0, 8, 2), ["판 2 가상 과제 (PJ-77)"])
        self.assertEqual(cell_lines(path, 0, 10, 2), ["첫째 줄", "둘째 줄"])
        self.assertEqual(cell_lines(path, 0, 12, 1), ["2027. 2. 1. ~", "2027. 5. 31."])
        self.assertEqual((cell_lines(path, 0, 12, 5), cell_lines(path, 0, 12, 9)), (["2 노드"], ["3 TB"]))
        self.assertEqual(cell_lines(path, 0, 15, 2), ["(1안) tester01  (2안) tester02"])
        self.assertEqual(cell_lines(path, 0, 15, 10), ["개별통보"])
        privacy, security = cell_lines(path, 0, 16, 2), cell_lines(path, 0, 17, 2)
        self.assertEqual(privacy[0].replace(" ", ""), "■동의□미동의")
        self.assertIn("개인정보보호법 제15조 1항", privacy[1])
        self.assertEqual(security[0].replace(" ", ""), "■동의□미동의")
        self.assertIn("제18조 및 제21조", security[1])
        sign = cell_lines(path, 0, 18, 0)
        self.assertEqual(sign[0], "2026 년 11 월 25 일")
        self.assertTrue(sign[1].startswith("신청인  홍길동") and sign[1].endswith("(날인)"))
        self.assertTrue(sign[2].startswith("확인자(부서장)  김부서") and sign[2].endswith("(날인)"))
        # [별지 5]처럼: 작성일은 가운데, 신청인·확인자 줄은 같은 들여쓰기(왼쪽 맞춤)
        with zipfile.ZipFile(path) as z:
            dom, head = etree.fromstring(z.read("Contents/section0.xml")), etree.fromstring(z.read("Contents/header.xml"))
        cell = dom.xpath("//hp:tbl", namespaces=NS)[0].xpath('./hp:tr/hp:tc[hp:cellAddr[@rowAddr="18" and @colAddr="0"]]', namespaces=NS)[0]
        shapes = []
        for para in cell.xpath("./hp:subList/hp:p", namespaces=NS):
            pr = head.xpath('//*[local-name()="paraPr"][@id="%s"]' % para.get("paraPrIDRef"))[0]
            shapes.append((pr.xpath('./*[local-name()="align"]/@horizontal')[0],
                           int(pr.xpath('.//*[local-name()="case"]//*[local-name()="left"]/@value')[0])))
        self.assertEqual(shapes[0], ("CENTER", 0))
        self.assertEqual(shapes[1], shapes[2])
        self.assertEqual(shapes[1][0], "LEFT")
        self.assertGreater(shapes[1][1], 20000)   # 칸 너비(약 47,800)의 절반쯤 들여 쓴다
        text = all_text(path)
        self.assertTrue(text.strip().startswith("[별지 제5호 서식]"), text[:40])
        self.assertNotIn("사용료", text)
        for needed in ("[ 개인정보 수집·이용에 대한 안내 ]", "성명, 부서/회사명, 전화번호, 직급/직위, 이메일 주소, 사용목적, ID",
                       "사용 희망 기간(기본 5년)", "제18조(사용자의 의무)", "제21조(사용자계정의 해지 및 제한 사유)",
                       "7. 관리자에게 부여받은 계정을 관리자의 승인 없이 제3자에게 양도한 때"):
            self.assertIn(needed, text)
        with zipfile.ZipFile(path) as z:
            self.assertEqual(z.infolist()[0].filename, "mimetype")
            self.assertEqual(z.read("mimetype"), b"application/hwp+zip")
            self.assertNotIn("Preview/PrvImage.png", z.namelist())

    def test_hwp_and_pdf_are_converted(self):
        if not os.access(settings.HPC_RHWP_BIN, os.X_OK):
            self.skipTest("문서 변환 도구가 없다")
        app = self.save()
        pdf = documents.document(app, "pdf")
        with open(pdf, "rb") as fh:
            self.assertEqual(fh.read(5), b"%PDF-")
        self.assertGreater(os.path.getsize(documents.document(app, "hwp")), 1000)

    def test_document_follows_saved_changes(self):
        app = self.save()
        first = os.path.dirname(documents.document(app, "hwpx"))
        self.act(self.owner, "save", app, **{k: v for k, v in form5(account_type="운영자").items() if k != "op"})
        app = self.fresh(app)
        path = documents.document(app, "hwpx")
        self.assertNotEqual(os.path.dirname(path), first)
        self.assertEqual(cell_lines(path, 0, 1, 2)[0][:3], " ■ ")


class ScreenTests(Form5Case):
    def setUp(self):
        super().setUp()
        self.c = Client()
        self.c.force_login(self.owner)

    def test_form_shows_version_2(self):
        html = self.c.get("/application/").content.decode()
        self.assertIn('name="template_id" value="2"', html)
        self.assertIn("[별지 제5호 서식] 초고성능컴퓨터 사용자 계정 신청서", html)
        self.assertIn('<fieldset class="hpc-account-type"><legend>1. 계정 구분</legend>', html)
        self.assertIn("운영자 (센터 및 시스템 운영관련 용역 업체 소속 직원)", html)
        self.assertIn('name="period_start" type="date" value="" min="2027-01-01" max="2027-06-30" required', html)
        self.assertIn("접수 회차의 사용 기간: 2027. 1. 1. ~ 2027. 6. 30. 이 기간을 넘을 수 없습니다.", html)   # 마침표 하나(2026-11-27: 「30.. 」이었다)
        self.assertNotIn("30.. ", html)
        self.assertIn('<select name="disk_unit"', html)
        self.assertIn('<option value="TB">TB</option>', html)
        self.assertIn('name="privacy" value="0" required', html)   # 미동의도 고를 수 있다(저장은 거절된다)
        self.assertNotIn('name="fee"', html)
        self.assertIn("사용료는 신청 때 받지 않습니다", html)
        self.assertIn("개별통보", html)
        # 2쪽 안내문 전문이 문서의 글자 그대로 접혀 있다
        self.assertIn("<summary>[ 개인정보 수집·이용에 대한 안내 ]</summary>", html)
        self.assertIn("<summary>[ 초고성능컴퓨팅 사용자 의무 및 계정 이용 관련 보안 규정 안내 ]</summary>", html)
        self.assertIn("사용기간 만료 30일 경과 후 자료를 삭제하여 자원을 재활용한다.", html)
        self.assertNotIn(" style=", html.split('<form method="post">', 1)[1].split("</form>", 1)[0])   # 인라인 스타일 없음

    def test_period_note_without_round(self):
        """회차가 없어지면 사용 기간 안내는 범위를 모른다는 문구다(작성 중 신청 고치기 화면)."""
        from applications import render

        from .base import no_round

        app = self.save()
        no_round()
        html = self.c.get(f"/application/?view=apply&id={app.pk}").content.decode()
        self.assertIn(f'<p class="hpc-field-help">{render.NEW_PERIOD_NO_ROUND}</p>', html)
        self.assertNotIn("접수 회차의 사용 기간:", html)

    def test_version_1_form_has_no_trial_wording(self):
        """판 1 작성 화면의 머리 문장·개인정보 안내·동의 칸에 시험·가상·테스트 문구가 없다(2026-11-27, P026과 같은 덮어쓰기)."""
        from applications import rules
        from core import texts

        formtpl.activate(1)
        html = self.c.get("/application/").content.decode()
        self.assertIn('name="template_id" value="1"', html)
        form_part = html.split('<form method="post">', 1)[1].split("</form>", 1)[0]   # 머리 문장은 아래에서 통째로 본다(회차 이름이 「가상 …」이다)
        for phrase in ("가상 정보", "(테스트", "테스트)", "시험 DB", "이 시험은", "테스트용"):
            self.assertNotIn(phrase, form_part)
        self.assertIn("<p>필수 항목을 채워 저장한 뒤 문서를 다운로드합니다. 연구내용은 PDF에서 줄바꿈을 확인해 주세요.</p>", html)
        self.assertIn("<details><summary>개인정보·보안 안내</summary><p>입력한 기관·성명·연락처·연구내용·계정명은 사이트 DB와 생성 문서에 "
                      f"저장됩니다. 보유기간: {rules.RETENTION_TEXT}. 원본 양식의 개인정보 안내와 보안 규정은 다운로드 문서에 유지됩니다.</p></details>",
                      html)   # 보유기간 문구는 결정 대기(M3-2)라 그대로
        self.assertIn('required >개인정보 안내 확인 및 동의</label>', html)
        self.assertIn('required >보안 서약 확인 및 동의</label>', html)
        self.assertIn("(테스트)", texts._texts()["tdfc0c00412be95b6274d"]["text"])   # 운영 사본(texts.json)은 고치지 않았다

    def test_save_through_the_screen_and_detail(self):
        response = self.c.post("/application/", form5(), HTTP_ACCEPT="application/json")
        self.assertEqual(response.status_code, 302, response.content[:300])   # 저장되면 신청현황으로 넘어간다
        app = Application.objects.get(owner=self.owner)
        self.assertEqual(app.data["_template_id"], 2)
        detail = self.c.get(f"/application-status/?view=detail&id={app.pk}").content.decode()
        self.assertIn("최종 적용: <strong>심사 결과 확정 후 안내</strong>", detail)
        self.assertNotIn("신청 희망", detail)
        self.assertIn("사용 기간 시작일", detail)
        edit = self.c.get(f"/application/?id={app.pk}").content.decode()
        self.assertIn('name="period_end" type="date" value="2027-05-31"', edit)
        self.assertIn("""<option value="TB" selected='selected'>TB</option>""", edit)
        self.assertIn("""name="security" value="1" required  checked='checked'>동의""", edit)

    def test_refusal_keeps_the_input(self):
        response = self.c.post("/application/", form5(period_end="2027-12-31"))
        html = response.content.decode()
        self.assertEqual(response.status_code, 400)
        self.assertIn("접수 회차의 사용 기간", html)
        self.assertIn('name="period_end" type="date" value="2027-12-31"', html)
        self.assertEqual(Application.objects.count(), 0)

    def test_preview_accepts_a_half_filled_form(self):
        response = self.c.post("/application/preview/", {"template_id": "2", "application_id": "0", "account_type": "전용", "name": "홍길동"})
        self.assertEqual(response.status_code, 200, response.content[:200])
        with zipfile.ZipFile(io.BytesIO(response.content)) as z:
            dom = etree.fromstring(z.read("Contents/section0.xml"))
        text = "\n".join("".join(t.itertext()) for t in dom.xpath("//hp:t", namespaces=NS))
        self.assertIn("■ 전용", text)
        self.assertIn("□  동의   □  미동의".replace("  ", " ").split()[0], text)
        self.assertEqual(self.c.post("/application/preview/", {"template_id": "1", "application_id": "0"}).status_code, 400)
        self.assertEqual(self.c.post("/application/preview/", {"template_id": "2", "application_id": "0", "period_start": "2027-13-01"}).status_code, 400)


class ESignTests(Form5Case):
    """이미지 전자서명(선택): 서버는 서명 없는 PDF와 「(날인)」의 자리만 준다. 서명 그림을 받는 주소·칸은 없다(브라우저 흐름: docs/p018/esign-flow.cjs)."""

    def setUp(self):
        super().setUp()
        self.c = Client()
        self.c.force_login(self.owner)

    def test_panel_is_outside_forms_and_has_no_named_inputs(self):
        app = self.save()
        html = self.c.get(f"/application-status/?view=detail&id={app.pk}").content.decode()
        panel = html[html.index('<section class="hpc-esign"'):html.index("</section>", html.index('<section class="hpc-esign"'))]
        self.assertIn("서명 그림은 서버로 보내지 않습니다", panel)
        self.assertEqual(panel.count('type="file"'), 2)
        self.assertNotIn(" name=", panel)   # 이름 없는 입력은 어떤 요청에도 실리지 않는다
        self.assertNotIn("<form", panel)
        before = html[:html.index('<section class="hpc-esign"')]
        self.assertEqual(before.count("<form"), before.count("</form>"), "전자서명 칸이 form 안에 들어가 있다")
        self.assertIn(f'data-pdf="/application-status/?view=download&amp;id={app.pk}&amp;format=pdf"', panel)
        self.assertIn('data-lib="/static/applications/vendor/pdf-lib/pdf-lib.min.js"', panel)
        self.assertIn('<script src="/static/applications/esign.js" defer></script>', html)
        self.assertIn('<input type="checkbox" data-esign-trim checked>', panel)   # 여백 자동 잘라내기(기본 켬). name 없음
        self.assertIn('data-esign-mode value="off" checked', panel)   # 기본은 미사용(기존 방식)

    def test_panel_only_for_the_owner_before_submission(self):
        app = self.save()
        staff = Client()
        staff.force_login(self.staff)
        self.assertNotIn("hpc-esign", staff.get(f"/application-status/?view=detail&id={app.pk}").content.decode())
        app = self.submit(app)
        app = self.move(app, "received")
        self.assertNotIn('class="hpc-esign"', self.c.get(f"/application-status/?view=detail&id={app.pk}").content.decode())

    def test_sign_slots_refusals(self):
        """남의 신청·없는 신청은 같은 403과 같은 문구(존재 여부를 흘리지 않는다). 보관 완료는 내려받기와 같이 400. 문서 변환 도구 없이 돈다."""
        app = self.save()
        other = Client()
        other.force_login(self.other)
        missing = other.get(f"/application-status/?view=signslots&id={app.pk + 1000}")
        theirs = other.get(f"/application-status/?view=signslots&id={app.pk}")
        self.assertEqual((missing.status_code, theirs.status_code), (403, 403))
        self.assertEqual(missing.json(), theirs.json())
        self.assertIn("no-store", theirs["Cache-Control"])
        self.assertEqual(self.c.get(f"/application-status/?view=signslots&id={app.pk + 1000}").status_code, 403)
        Application.objects.filter(pk=app.pk).update(data={**app.data, "_purged": True})
        purged = self.c.get(f"/application-status/?view=signslots&id={app.pk}")
        self.assertEqual((purged.status_code, purged.json()["message"]), (400, "보관 완료 신청은 내려받을 수 없습니다."))

    def test_sign_slots(self):
        if not os.access(settings.HPC_RHWP_BIN, os.X_OK):
            self.skipTest("문서 변환 도구가 없다")
        app = self.save()
        response = self.c.get(f"/application-status/?view=signslots&id={app.pk}")
        self.assertEqual(response.status_code, 200)
        self.assertIn("no-store", response["Cache-Control"])
        slots = response.json()["slots"]
        self.assertEqual(sorted(slots), ["applicant", "approver"])
        for slot in slots.values():   # A4(595×842pt) 안, 1쪽 아래쪽의 서명 줄
            self.assertEqual(slot["page"], 0)
            self.assertTrue(60 < slot["x"] < 560 and 40 < slot["y"] < 400, slot)
        self.assertGreater(slots["applicant"]["y"], slots["approver"]["y"])   # 신청인 줄이 위
        # 본문이 길어지면 서명 줄이 내려가거나 다음 쪽으로 넘어간다 — 고정 좌표가 아니다
        self.act(self.owner, "save", app, **{k: v for k, v in form5(method=chr(10).join(f"{i}단계 수행 내용" for i in range(1, 16))).items() if k != "op"})
        moved = self.c.get(f"/application-status/?view=signslots&id={app.pk}").json()["slots"]
        self.assertNotEqual((moved["applicant"]["page"], moved["applicant"]["y"]), (slots["applicant"]["page"], slots["applicant"]["y"]))
        other = Client()
        other.force_login(self.other)
        self.assertEqual(other.get(f"/application-status/?view=signslots&id={app.pk}").status_code, 403)   # 남의 신청(권한 없음, 2026-11-27: 400이었다)
        self.assertEqual(self.c.post(f"/application-status/?view=signslots&id={app.pk}", {"x": "1"}).status_code, 400)   # 쓰기 동작이 아니다

    def test_version_1_documents_also_have_slots(self):
        if not os.access(settings.HPC_RHWP_BIN, os.X_OK):
            self.skipTest("문서 변환 도구가 없다")
        formtpl.activate(1)
        old = Application.objects.get(pk=service.process(self.owner, form(confirm_duplicate="1"), {})["id"])
        self.assertEqual(sorted(documents.sign_slots(old)), ["applicant", "approver"])

    def test_slots_are_found_when_the_sign_line_wraps(self):
        """이름·부서장 이름이 길어 서명 줄이 넘어가면 「(」와 「날인)」이 다른 줄로 갈린다(운영의 옛 신청에서 봤다). 그래도 두 칸을 찾는다."""
        if not os.access(settings.HPC_RHWP_BIN, os.X_OK):
            self.skipTest("문서 변환 도구가 없다")
        for n, extra in ((29, "i"), (30, "i"), (33, ""), (33, "i"), (39, "i")):   # 줄이 표시 한가운데에서 갈리는 길이들
            name, approver = "가" * n + extra, "나" * n + extra
            app = self.save(name=name, approver=approver, project=f"줄 넘김 {len(name)}")
            slots = documents.sign_slots(app)
            self.assertEqual(sorted(slots), ["applicant", "approver"], name)
            for slot in slots.values():
                self.assertTrue(40 < slot["x"] < 570, slot)

    def test_vendored_library_has_no_eval(self):
        base = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static", "applications")
        with open(os.path.join(base, "vendor", "pdf-lib", "pdf-lib.min.js"), encoding="utf-8") as fh:
            library = fh.read()
        with open(os.path.join(base, "esign.js"), encoding="utf-8") as fh:
            script = fh.read()
        for text in (library, script):
            self.assertNotIn("eval(", text)
            self.assertNotIn("new Function(", text)
        # 전자서명 스크립트가 서버에 보내는 요청은 GET 둘뿐이다(쓰기 요청·양식 전송이 없다)
        self.assertEqual(script.count("fetch("), 2)
        self.assertNotIn("method:", script)
        self.assertNotIn("FormData", script)
        self.assertNotIn("XMLHttpRequest", script)
        self.assertNotIn("sendBeacon", script)


class LifecycleTests(Form5Case):
    """판 2 신청(사용료 희망 없음)이 제출 → 보완 → 접수 → 심사 → 선발 → 결과 안내 → 보관까지 판 1과 같은 길을 지난다."""

    def test_version_2_goes_through_review_selection_and_result(self):
        from django.core import mail

        from applications import archive, mailer
        from applications.models import Mail

        app = self.save()
        self.assertNotIn("fee", app.data)
        app = self.submit(app)
        app = self.move(app, "needs_revision")
        service.process(self.owner, {**form5(purpose="고친 목적"), "id": str(app.pk), "version": str(app.version)}, {})
        app = self.submit(self.fresh(app))
        self.mark_clean(app)
        for target in ("received", "review", "committee"):
            app = self.move(app, target)
        self.act(self.staff, "staff", app, alloc_nodes="2", alloc_disk="3", issued_account="tester01", fee_final="free")
        app = self.move(self.fresh(app), "selected")
        self.assertEqual((app.state, app.data["_template_id"], app.data["purpose"]), ("selected", 2, "고친 목적"))

        staff, owner = Client(), Client()
        staff.force_login(self.staff)
        owner.force_login(self.owner)
        for client in (staff, owner):
            page = client.get(f"/application-status/?view=detail&id={app.pk}")
            self.assertEqual(page.status_code, 200)
            html = page.content.decode()
            self.assertIn("사용 기간 시작일", html)
            self.assertNotIn("신청 희망", html)
        self.assertIn("최종 적용: <strong>", owner.get(f"/application-status/?view=detail&id={app.pk}").content.decode())
        self.assertEqual(staff.get("/application-status/").status_code, 200)
        self.assertEqual(owner.get("/my-page/").status_code, 200)
        for fmt in ("hwpx", "pdf"):
            self.assertEqual(staff.get(f"/application-status/?view=download&id={app.pk}&format={fmt}").status_code, 200)
        # 안내 메일: 대기열에 든 것이 모두 나가고 본문에 「희망」 사용료 문구가 없다
        mailer.run()
        self.assertEqual(Mail.objects.filter(status="failed").count(), 0, list(Mail.objects.values_list("status", "kind")))
        for message in mail.outbox:
            self.assertNotIn("희망", message.body)
        self.assertGreater(Mail.objects.count(), 0)
        archive.run()
