"""관리 화면(/manage/hpc/…)과 담당자 처리 화면: 역할별 접근, CSRF, 설정의 검사 범위와 변경 기록, 일괄 메일 화면 흐름.

기준: B 10절(운영 설정·회차 설정·처리 양식과 사유 목록), C 2.2·3·4절, notify.php·app-settings.php·intake-round.php·bulk-mail.php·decision-ui.php.
"""
from datetime import timedelta
from html import unescape
from urllib.parse import quote

from django.conf import settings
from django.core import mail
from django.test import Client
from django.utils import timezone

from accounts.errors import Refused
from applications import config, mailer
from applications.models import BulkCampaign, BulkDraft, Mail, Setting, SettingLog

from .base import AppTestCase, member, role_member, no_round

PAGES = {"index": "/manage/hpc/", "notify": "/manage/hpc/notify-settings/", "app": "/manage/hpc/app-settings/",
         "round": "/manage/hpc/intake-round/", "bulk": "/manage/hpc/bulk-mail/", "log": "/manage/hpc/notice-log/"}
REVIEWER_PAGES = {"index", "log"}
NOTIFY_OK = {"reasons_needs_revision": "서명·날인 누락\n기타", "reasons_rejected": "자원 여건 부족", "digest_to": "", "digest_time": "09:00"}
APP_OK = {"upload_mb": "10", "demo_receipt": "1", "correction_days": "0", "round_limit": "0", "notice_log_days": "0",
          "bulk_mask_days": "0"}
ROUND_OK = {"op": "save", "round_name": "2027년 하반기", "intake_start": "2027-03-01T09:00", "intake_end": "2027-03-31T18:00",
            "use_start": "2027-07-01", "use_end": "2027-12-31", "year": "2027", "notice_url": ""}


class ManageBase(AppTestCase):
    def setUp(self):
        super().setUp()
        plain = member("plain-staff@example.org", verified=False)
        plain.is_staff = True
        plain.save()
        self.people = {
            "회원": self.other, "그룹 없는 is_staff": plain, "내용 담당": role_member("content@example.org", "내용 담당"),
            "심사 담당": role_member("reviewer@example.org", "심사 담당"),
            "사이트 관리자": role_member("site-admin@example.org", "사이트 관리자"), "superuser": self.staff,
        }
        self.admin = self.people["사이트 관리자"]

    def client_for(self, user, **kwargs):
        client = Client(**kwargs)
        if user:
            client.force_login(user)
        return client

    def text(self, response):
        return unescape(response.content.decode())


class AccessTests(ManageBase):
    def test_pages_by_role(self):
        anonymous = Client()
        for name, url in PAGES.items():
            response = anonymous.get(url)
            self.assertEqual(response.status_code, 302, name)  # 로그인 뒤 연 주소로 돌아가게 그 주소를 싣는다(2026-11-27)
            self.assertTrue(response["Location"].startswith("/my-page/?redirect_to="), name)
            self.assertIn(quote(url, safe=""), response["Location"], name)
        for role, user in self.people.items():
            client = self.client_for(user)
            for name, url in PAGES.items():
                with self.subTest(role=role, page=name):
                    response = client.get(url)
                    if role == "회원":
                        self.assertEqual((response.status_code, response["Location"]), (302, "/my-page/"))
                    elif role in ("그룹 없는 is_staff", "내용 담당") or (role == "심사 담당" and name not in REVIEWER_PAGES):
                        self.assertEqual(response.status_code, 403)
                    else:
                        self.assertEqual(response.status_code, 200)
                        self.assertIn("no-store", response["Cache-Control"])

    def test_denied_messages(self):
        client = self.client_for(self.people["심사 담당"])
        for name, message in [("notify", "사유·알림 설정을 바꿀 권한이 없습니다."), ("app", "신청 운영 설정을 바꿀 권한이 없습니다."),
                              ("round", "접수 기간을 바꿀 권한이 없습니다."), ("bulk", "일괄 메일을 다룰 권한이 없습니다.")]:
            self.assertContains(client.get(PAGES[name]), message, status_code=403)
        self.assertContains(self.client_for(self.people["내용 담당"]).get(PAGES["log"]), "신청 알림 기록을 볼 권한이 없습니다.", status_code=403)

    def test_posts_by_role_change_nothing_without_the_role(self):
        posts = {"notify": {**NOTIFY_OK, "receipt_mail": "1"}, "app": {**APP_OK, "upload_mb": "5"}, "round": ROUND_OK,
                 "bulk": {"action": "hpc_bulk_settings", "enabled": "1", "per_hour": "7"}}
        for role, user in self.people.items():
            allowed = role in ("사이트 관리자", "superuser")
            client = self.client_for(user)
            for name, data in posts.items():
                with self.subTest(role=role, page=name):
                    Setting.objects.all().delete()
                    SettingLog.objects.all().delete()
                    response = client.post(PAGES[name], data)
                    self.assertEqual(response.status_code, 302 if allowed or role == "회원" else 403)
                    self.assertEqual(Setting.objects.exists(), allowed)
                    self.assertEqual(SettingLog.objects.count(), 1 if allowed else 0)

    def test_csrf(self):
        client = self.client_for(self.admin, enforce_csrf_checks=True)
        for name, data in [("notify", NOTIFY_OK), ("app", APP_OK), ("round", ROUND_OK),
                           ("bulk", {"action": "hpc_bulk_settings", "enabled": "1", "per_hour": "7"})]:
            self.assertEqual(client.post(PAGES[name], data).status_code, 403, name)
        self.assertFalse(Setting.objects.exclude(pk="intake_round").exists())  # 시험 기본 회차 말고는 설정 행이 없다
        page = client.get(PAGES["notify"])
        token = page.context["csrf_token"]
        self.assertIn('name="csrfmiddlewaretoken"', page.content.decode())
        self.assertEqual(client.post(PAGES["notify"], {**NOTIFY_OK, "csrfmiddlewaretoken": str(token)}).status_code, 302)

    def test_admin_index_links_and_member_admin_by_role(self):
        reviewer = self.client_for(self.people["심사 담당"])
        page = reviewer.get("/manage/").content.decode()
        self.assertIn('href="/manage/hpc/notice-log/"', page)
        self.assertNotIn('href="/manage/hpc/bulk-mail/"', page)
        self.assertEqual(reviewer.get("/manage/accounts/user/").status_code, 403, "회원 관리는 사이트 관리자만")
        self.assertEqual(reviewer.get("/manage/accounts/iprule/").status_code, 403)
        admin = self.client_for(self.admin)
        page = admin.get("/manage/").content.decode()
        self.assertIn('href="/manage/hpc/bulk-mail/"', page)
        self.assertEqual(admin.get("/manage/accounts/user/").status_code, 200)
        self.assertEqual(admin.get("/manage/accounts/iprule/").status_code, 200)
        plain = self.client_for(self.people["그룹 없는 is_staff"]).get("/manage/").content.decode()
        self.assertNotIn("/manage/hpc/", plain)

    def test_site_admin_cannot_grant_superuser_or_edit_superuser(self):
        admin = self.client_for(self.admin)
        form = admin.get(f"/manage/accounts/user/{self.other.pk}/change/").content.decode()
        self.assertNotIn('name="is_superuser"', form)
        self.assertNotIn('name="user_permissions"', form)
        self.assertIn('name="groups"', form)
        self.assertEqual(admin.post(f"/manage/accounts/user/{self.staff.pk}/change/", {"email": "x@example.org"}).status_code, 403)


class NotifySettingsTests(ManageBase):
    def post(self, **over):
        return self.client_for(self.admin).post(PAGES["notify"], {**NOTIFY_OK, **over})

    def test_checks(self):
        cases = [
            (dict(reasons_needs_revision="가" * 61), "보완 요청 사유는 한 줄에 60자 이내로 적어 주세요: " + "가" * 20 + "…"),
            (dict(reasons_rejected="\n".join(f"사유 {i}" for i in range(20))), "미선정 사유는 「기타」를 빼고 19개까지 둘 수 있습니다."),
            (dict(digest_to="not-an-address"), "받는 주소 형식을 확인해 주세요. 주소는 한 줄에 하나씩(또는 쉼표로 나눠) 적습니다."),
            (dict(digest="1"), "담당자 묶음 알림을 켜려면 받는 주소를 하나 이상 적어 주세요."),
            (dict(digest_to=",".join(f"team{i}@example.org" for i in range(11))), "받는 주소는 10개까지 적을 수 있습니다."),
            (dict(digest_time="24:00"), "보내는 시각을 00:00~23:59 형식(예: 09:00)으로 적어 주세요."),
            (dict(digest_time="9:00"), "보내는 시각을 00:00~23:59 형식(예: 09:00)으로 적어 주세요."),
        ]
        for over, message in cases:
            with self.subTest(message=message):
                response = self.post(**over)
                self.assertEqual(response.status_code, 400)
                self.assertIn(message, self.text(response))
                self.assertIn("사유·알림 설정으로 돌아가기", self.text(response))
        self.assertFalse(Setting.objects.exclude(pk="intake_round").exists())  # 시험 기본 회차 말고는 설정 행이 없다
        self.assertEqual(SettingLog.objects.count(), 0)

    def test_save_cleans_reasons_and_addresses_and_logs(self):
        response = self.post(reasons_needs_revision="기타\n  서명 누락  \n서명 누락\n\n공문 없음", reasons_rejected="",
                             digest_to="Team@example.org; team@example.org,\nsecond@example.org", digest="1", receipt_mail="1",
                             digest_time="18:30")
        self.assertEqual((response.status_code, response["Location"]), (302, "/manage/hpc/notify-settings/?saved=1"))
        s = config.notify_settings()
        self.assertEqual(s["reasons"], {"needs_revision": ["서명 누락", "공문 없음", "기타"], "rejected": ["기타"]})
        self.assertEqual((s["digest_to"], s["digest"], s["receipt_mail"], s["digest_time"]),
                         (["Team@example.org", "second@example.org"], True, True, "18:30"))
        self.assertIsNotNone(config.digest_cursor(), "처음 켜면 켠 때부터 센다")
        entry = SettingLog.objects.get()
        self.assertEqual((entry.key, entry.by_id), ("notify_settings", self.admin.pk))
        self.assertEqual(entry.entry, {"receipt_mail": True, "digest": True, "digest_to": ["Team@example.org", "second@example.org"],
                                       "digest_time": "18:30", "reasons_changed": True})
        page = self.text(self.client_for(self.admin).get(PAGES["notify"] + "?saved=1"))
        for expected in ("설정을 저장했습니다.", "신청인 접수 확인 메일: <strong>켜짐</strong>", "켜짐 (매일 18:30 KST 이후 한 번)",
                         "설정 변경 기록 (최근 30건)", "서명 누락\n공문 없음\n기타"):
            self.assertIn(expected, page)
        self.assertNotIn("담당자 알림 받는 주소가 설정되지 않았습니다.", page)

    def test_default_page_shows_warning_and_defaults(self):
        page = self.text(self.client_for(self.admin).get(PAGES["notify"]))
        for expected in ("담당자 알림 받는 주소가 설정되지 않았습니다.", "신청인 접수 확인 메일: <strong>꺼짐</strong> · 담당자 묶음 알림: <strong>꺼짐</strong>",
                         "서명·날인 누락\n신청서 항목 기재 오류·누락\n자원 요구량 근거 부족\n과제 정보 확인 필요\n기타",
                         "자원 여건 부족\n과제 적합성 미흡\n동일 과제 중복 신청\n기타", 'name="digest_time" type="time" required value="09:00"'):
            self.assertIn(expected, page)

    def test_log_keeps_last_thirty(self):
        for i in range(33):
            self.assertEqual(self.post(digest_time=f"10:{i:02d}").status_code, 302)
        self.assertEqual(self.post(digest_time="99:99").status_code, 400)
        logs = list(SettingLog.objects.filter(key="notify_settings").order_by("pk"))
        self.assertEqual((len(logs), logs[0].entry["digest_time"], logs[-1].entry["digest_time"]), (30, "10:03", "10:32"))
        self.assertFalse(logs[-1].entry["reasons_changed"])

    def test_reason_list_drives_the_decision_form_and_the_server_check(self):
        self.post(reasons_needs_revision="새 보완 사유", reasons_rejected="새 미선정 사유")
        app = self.build("review")
        page = self.text(self.client_for(self.people["심사 담당"]).get(f"/application-status/?view=detail&id={app.pk}"))
        self.assertIn('<optgroup label="보완 요청 사유" data-state="needs_revision"><option value="새 보완 사유">새 보완 사유</option>'
                      '<option value="기타">기타</option></optgroup><optgroup label="미선정 사유" data-state="rejected">'
                      '<option value="새 미선정 사유">새 미선정 사유</option><option value="기타">기타</option></optgroup>', page)
        with self.assertRaises(Refused) as caught:
            self.act(self.staff, "transition", app, next="rejected", reason="자원 여건 부족")
        self.assertEqual(caught.exception.message, "고른 처리 사유가 지금 사유 목록에 없습니다. 화면을 새로고침한 뒤 다시 골라 주세요.")
        self.act(self.staff, "transition", app, next="rejected", reason="새 미선정 사유")
        self.assertEqual(self.fresh(app).history[-1]["text"], "사유: 새 미선정 사유")
        self.post(reasons_needs_revision="", reasons_rejected="")  # 목록을 바꿔도 이미 처리한 신청의 사유는 그대로
        self.assertEqual(self.fresh(app).history[-1]["reason"], "새 미선정 사유")


class AppSettingsTests(ManageBase):
    def post(self, **over):
        data = {**APP_OK, **over}
        return self.client_for(self.admin).post(PAGES["app"], {k: v for k, v in data.items() if v is not None})

    def test_ranges(self):
        upload = "첨부 크기 한도는 1~10(MB) 사이의 정수로 적어 주세요."
        cases = [(dict(upload_mb="0"), upload), (dict(upload_mb="11"), upload), (dict(upload_mb="100"), upload), (dict(upload_mb=""), upload),
                 (dict(upload_mb="1.5"), upload), (dict(upload_mb="-1"), upload),
                 (dict(correction_days="3651"), "결과 정정 요청 기간은(는) 0~3650 사이의 정수로 적어 주세요(0 = 끔·제한 없음)."),
                 (dict(correction_days="-1"), "결과 정정 요청 기간은(는) 0~3650 사이의 정수로 적어 주세요(0 = 끔·제한 없음)."),
                 (dict(round_limit="101"), "회차당 신청 건수 한도은(는) 0~100 사이의 정수로 적어 주세요(0 = 끔·제한 없음)."),
                 (dict(notice_log_days="x"), "알림 기록 정리 기간은(는) 0~3650 사이의 정수로 적어 주세요(0 = 끔·제한 없음)."),
                 (dict(bulk_mask_days="3651"), "일괄 메일 받는 사람 가림 기간은(는) 0~3650 사이의 정수로 적어 주세요(0 = 끔·제한 없음).")]
        for over, message in cases:
            with self.subTest(**over):
                response = self.post(**over)
                self.assertEqual(response.status_code, 400)
                self.assertIn(message, self.text(response))
        self.assertFalse(Setting.objects.exclude(pk="intake_round").exists())  # 시험 기본 회차 말고는 설정 행이 없다
        for over in (dict(upload_mb="1"), dict(upload_mb="10"), dict(correction_days="3650", round_limit="100", notice_log_days="3650",
                                                                     bulk_mask_days="3650"), dict(correction_days="")):
            self.assertEqual(self.post(**over).status_code, 302, over)

    def test_save_and_log_old_new(self):
        self.post(upload_mb="3", demo_receipt=None, correction_days="14", round_limit="2", site_purge="1", notice_log_days="90",
                  bulk_mask_days="30", **{"letter_types[]": ["전용", "모르는 유형"]})  # 옛 칸 이름은 받지 않는다(P030)
        expect = {"upload_mb": 3, "demo_receipt": False, "correction_days": 14, "round_limit": 2, "site_purge": True, "notice_log_days": 90,
                  "bulk_mask_days": 30}
        self.assertEqual(config.app_settings(), expect)
        self.assertEqual(config.upload_max_bytes(), 3 * 1024 * 1024)
        entry = SettingLog.objects.get(key="app_settings").entry
        self.assertEqual((entry["old"]["upload_mb"], entry["old"]["demo_receipt"], entry["new"]), (10, True, expect))
        page = self.text(self.client_for(self.admin).get(PAGES["app"]))
        self.assertIn('name="upload_mb" type="number" min="1" max="10" required value="3"', page)
        self.assertIn(f"지금 새 접수번호: <strong>HPC-{timezone.localdate().year}-000000</strong> 형식 · 첨부 크기 한도: <strong>파일당 3MB</strong>", page)
        self.assertNotIn("PHP", page)

    def test_stored_value_out_of_range_reads_as_default(self):
        Setting.objects.create(key="app_settings", value={"upload_mb": 50, "correction_days": 99999})
        self.assertEqual((config.app_settings()["upload_mb"], config.app_settings()["correction_days"]), (10, 0))


class RoundSettingsTests(ManageBase):
    def post(self, **over):
        data = {**ROUND_OK, **over}
        return self.client_for(self.admin).post(PAGES["round"], {k: v for k, v in data.items() if v is not None})

    def test_checks(self):
        no_round()  # 회차 설정이 없는 데서 시작한다
        cases = [
            (dict(round_name=""), "회차 이름을 60자 이내로 입력해 주세요. 예: 2027년 상반기"),
            (dict(round_name="가" * 61), "회차 이름을 60자 이내로 입력해 주세요. 예: 2027년 상반기"),
            (dict(intake_start="2027-02-30T09:00"), "접수 시작을(를) 날짜와 시각으로 입력해 주세요."),
            (dict(intake_end="내일"), "접수 마감을(를) 날짜와 시각으로 입력해 주세요."),
            (dict(intake_end="2027-03-01T09:00"), "접수 마감은 접수 시작보다 뒤여야 합니다."),
            (dict(use_start="2027-7-1"), "사용 시작일을(를) 날짜로 입력해 주세요."),
            (dict(use_end="2027-06-30"), "사용 종료일은 사용 시작일과 같거나 뒤여야 합니다."),
            (dict(year="1999"), "사용 연도(접수번호 연도)를 네 자리 숫자로 입력해 주세요."),
            (dict(year="2101"), "사용 연도(접수번호 연도)를 네 자리 숫자로 입력해 주세요."),
            (dict(notice_url="ftp://example.org/x"), "공식 안내 링크는 http:// 또는 https://로 시작하는 500자 이내 주소로 적어 주세요."),
            (dict(notice_url="https://example.org/" + "a" * 500), "공식 안내 링크는 http:// 또는 https://로 시작하는 500자 이내 주소로 적어 주세요."),
            (dict(op="other"), "지원하지 않는 작업입니다."), (dict(op="clear"), "회차 설정 해제 확인란에 체크해 주세요."),
        ]
        for over, message in cases:
            with self.subTest(**over):
                response = self.post(**over)
                self.assertEqual(response.status_code, 400)
                self.assertIn(message, self.text(response))
        self.assertIsNone(config.current_round())

    def test_save_keep_code_new_round_and_clear(self):
        no_round()  # 회차 설정이 없는 데서 시작한다
        self.assertFalse(config.intake_open())
        self.assertIn("현재: 회차 설정 없음</strong> — 접수가 닫혀 있습니다(새 신청과 첫 제출을 받지 않습니다).",
                      self.text(self.client_for(self.admin).get(PAGES["round"])))
        self.assertEqual(self.post(notice_url="https://example.org/notice")["Location"], "/manage/hpc/intake-round/?saved=save")
        r = config.current_round()
        self.assertEqual((r["id"], r["name"], r["start"], r["end"], r["use_start"], r["use_end"], r["year"], r["notice_url"], r["updated_by"]),
                         ("base", "2027년 하반기", "2027-03-01 09:00", "2027-03-31 18:00", "2027-07-01", "2027-12-31", 2027,
                          "https://example.org/notice", self.admin.pk))
        self.assertNotIn("letter_types", r)
        self.assertEqual(config.usage_period_text(), "2027. 7. 1. ~ 2027. 12. 31.")
        self.assertFalse(config.intake_open())
        page = self.text(self.client_for(self.admin).get(PAGES["round"] + "?saved=save"))
        for expected in ("접수 기간을 저장했습니다.", "현재: 2027년 하반기 · 접수 전</strong> (회차 코드 base)", "회차 설정 해제",
                         'name="intake_start" type="datetime-local" required value="2027-03-01T09:00"'):
            self.assertIn(expected, page)
        self.post(round_name="이름만 고침", letter_mode="custom", **{"letter_types[]": ["공동활용"]})  # 옛 칸 이름은 받지 않는다(P030)
        r = config.current_round()
        self.assertEqual((r["id"], r["name"]), ("base", "이름만 고침"))
        self.assertNotIn("letter_types", r)
        self.assertNotIn("공문", self.text(self.client_for(self.admin).get(PAGES["round"])))
        self.post(new_round="1")
        code = config.current_round()["id"]
        self.assertRegex(code, r"\Ar\d{14}\Z")
        self.post(round_name="새 회차 이름")
        self.assertEqual(config.current_round()["id"], code, "이름만 고치면 회차 코드는 그대로")
        self.assertEqual(self.post(op="clear", confirm_clear="1")["Location"], "/manage/hpc/intake-round/?saved=clear")
        self.assertIsNone(config.current_round())
        self.assertFalse(config.intake_open())  # 해제하면 접수가 닫힌다(P009. 전에는 늘 열림으로 돌아갔다)
        log = [e.entry["op"] for e in SettingLog.objects.filter(key="intake_round").order_by("pk")]
        self.assertEqual(log, ["save", "save", "save", "save", "clear"])
        self.assertEqual(SettingLog.objects.filter(key="intake_round").order_by("-pk").first().entry["previous"]["id"], code)
        self.assertIn(code, mailer.bulk_rounds(), "해제한 회차도 일괄 메일의 회차 선택지에 남는다")
        page = self.text(self.client_for(self.admin).get(PAGES["round"] + "?saved=clear"))
        self.assertIn("현재: 회차 설정 없음", page)
        self.assertIn("회차 설정을 해제했습니다. 이제 접수는 닫혀 있고, 사용기간은 예전 고정 문구로 출력합니다.", page)
        self.assertNotIn("항상 접수", page)
        self.assertNotIn("언제든 새 신청", page)

    def test_open_round_is_used_by_the_application_form(self):
        today = timezone.localdate()
        self.post(intake_start=f"{today - timedelta(days=1)}T00:00", intake_end=f"{today + timedelta(days=1)}T23:59")
        self.assertTrue(config.intake_open())
        page = self.text(self.client_for(self.owner).get("/application/"))
        self.assertIn("접수 회차: 2027년 하반기 · 접수 기간: ", page)


class BulkScreenTests(ManageBase):
    def setUp(self):
        super().setUp()
        self.apps = [self.build("selected", user=member(f"sel-{i}@example.org"), project=f"가상 과제 {i}", project_no=f"PJ-S{i}")
                     for i in range(2)]
        Mail.objects.all().delete()
        self.client = self.client_for(self.admin)

    def test_settings_range_and_log(self):
        for value in ("0", "501", "", "x"):
            response = self.client.post(PAGES["bulk"], {"action": "hpc_bulk_settings", "enabled": "1", "per_hour": value})
            self.assertEqual(response.status_code, 400)
            self.assertIn("시간당 최대 발송 수는 1~500 사이 숫자로 적어 주세요.", self.text(response))
        self.assertEqual(config.bulk_settings(), {"enabled": False, "per_hour": 100})
        for value in ("1", "500"):
            self.assertEqual(self.client.post(PAGES["bulk"], {"action": "hpc_bulk_settings", "enabled": "1", "per_hour": value}).status_code, 302)
        self.assertEqual(config.bulk_settings(), {"enabled": True, "per_hour": 500})
        self.assertEqual([e.entry for e in SettingLog.objects.filter(key="bulk_settings").order_by("pk")],
                         [{"enabled": True, "per_hour": 1}, {"enabled": True, "per_hour": 500}])
        self.assertIn("「일괄 메일 보내기」: <strong>켜짐</strong> · 시간당 최대 400통", self.text(self.client.get(PAGES["bulk"] + "?tab=settings")))

    def test_compose_preview_send_cancel_flow(self):
        compose = self.text(self.client.get(PAGES["bulk"]))
        for expected in ("「일괄 메일 보내기」 설정이 <strong>꺼져 있습니다</strong>.", "조건에 맞는 신청 <strong>2건</strong> · 보낼 수 있는 받는 사람 <strong>2명</strong>",
                         "se***@example.org", "<code>{이름}</code>", "보내는 주소: <code>no-reply@example.org</code>",
                         '<a href="/manage/hpc/mail/signature/">메일함 서명</a>'):
            self.assertIn(expected, compose)
        self.assertNotIn("[슈퍼컴퓨팅센터·모의]", compose, "P029: 제목 머리말을 붙이지 않는다")
        self.assertNotIn("sel-0@example.org", compose, "받는 주소는 가려서 보인다")
        ids = [str(a.pk) for a in self.apps]
        data = {"action": "hpc_bulk_preview", "round": "", "state": "selected", "ids[]": ids, "subject": "안내 {접수번호}", "body": "{이름} 님께"}
        response = self.client.post(PAGES["bulk"], data)
        token = BulkDraft.objects.get().token
        self.assertEqual(response["Location"], f"/manage/hpc/bulk-mail/?tab=preview&draft={token}")
        preview = self.text(self.client.get(response["Location"]))
        receipt = self.fresh(self.apps[0]).receipt
        for expected in (f'<span id="bulk-preview-subject">안내 {receipt}</span>', '<pre id="bulk-preview-body">홍길동 님께</pre>',
                         "<strong>2명에게 보냅니다.</strong>", "지금은 「일괄 메일 보내기」 설정이 꺼져 있어 아래 단추를 눌러도 보내지 않습니다."):
            self.assertIn(expected, preview)
        send = {"action": "hpc_bulk_send", "draft": token, "n": "2", "confirm": "1"}
        refused = self.client.post(PAGES["bulk"], send)
        self.assertEqual(refused.status_code, 400)
        self.assertIn("설정이 꺼져 있어 보내지 않았습니다.", self.text(refused))
        self.assertEqual((BulkCampaign.objects.count(), Mail.objects.count()), (0, 0))
        self.client.post(PAGES["bulk"], {"action": "hpc_bulk_settings", "enabled": "1", "per_hour": "1"})
        made = self.client.post(PAGES["bulk"], send)
        self.assertEqual(made["Location"], f"/manage/hpc/bulk-mail/?tab=detail&c={token}&created=1")
        self.assertEqual(self.client.post(PAGES["bulk"], send)["Location"], f"/manage/hpc/bulk-mail/?tab=detail&c={token}&dup=1")
        self.assertEqual((BulkCampaign.objects.count(), Mail.objects.filter(kind="bulk").count(), len(mail.outbox)), (1, 2, 0))
        detail = self.text(self.client.get(made["Location"]))
        for expected in ("2명에게 보낼 일괄 메일을 만들었습니다.", '<strong id="bulk-campaign-status">보내는 중</strong>', "남은 발송 중지", "발송 대기"):
            self.assertIn(expected, detail)
        self.assertEqual(BulkCampaign.objects.get().filter.get("plain"), 1)
        mailer.run()
        self.assertEqual(len(mail.outbox), 1, "시간당 1통")
        sent = mail.outbox[0]
        self.assertEqual((sent.subject, sent.body, sent.from_email), (f"안내 {receipt}", "홍길동 님께", settings.DEFAULT_FROM_EMAIL),
                         "P029: 쓴 그대로, 알림용 보내는 주소로")
        cancel = {"action": "hpc_bulk_cancel", "c": token}
        self.assertIn("중지 확인란에 체크해 주세요.", self.text(self.client.post(PAGES["bulk"], cancel)))
        stopped = self.client.post(PAGES["bulk"], {**cancel, "confirm_cancel": "1"})
        self.assertEqual(stopped["Location"], f"/manage/hpc/bulk-mail/?tab=detail&c={token}&cancelled=1")
        detail = self.text(self.client.get(stopped["Location"]))
        for expected in ("중지했습니다. 남은 1명에게는 보내지 않습니다.", '<strong id="bulk-campaign-status">중지함</strong>',
                         "메일 시스템 접수 · 수신 미확인", "보냄 1 · 실패 0 · 대기 0 · 제외 0 · 중지 1"):
            self.assertIn(expected, detail)
        self.assertNotIn("남은 발송 중지", detail)
        log = self.text(self.client.get(PAGES["bulk"] + "?tab=log"))
        self.assertIn("<td>2명</td><td>1</td><td>0</td><td>0</td><td>1</td><td>중지함</td>", log)
        notice_log = self.text(self.client.get(PAGES["log"]))
        self.assertIn("<td>일괄 메일</td><td>2명</td>", notice_log)

    def test_compose_prefills_mailbox_signature(self):
        """P029: 새로 쓸 때 본문 아래에 담당자 메일함 서명을 미리 넣는다. 미리 보기에서 고치러 돌아오면 쓴 본문 그대로."""
        from staffmail import send as staffmail_send

        staffmail_send.save_signature("슈퍼컴퓨팅센터 담당자 드림", self.admin)
        compose = self.text(self.client.get(PAGES["bulk"]))
        self.assertIn("required>\n\n슈퍼컴퓨팅센터 담당자 드림</textarea>", compose)
        ids = [str(a.pk) for a in self.apps]
        self.client.post(PAGES["bulk"], {"action": "hpc_bulk_preview", "round": "", "state": "selected", "ids[]": ids, "subject": "안내",
                                         "body": "본문\n\n바꾼 서명"})
        token = BulkDraft.objects.get().token
        again = self.text(self.client.get(PAGES["bulk"] + f"?draft={token}"))
        self.assertIn("required>본문\n\n바꾼 서명</textarea>", again)
        self.assertNotIn("담당자 드림</textarea>", again)
        staffmail_send.save_signature("", self.admin)
        self.assertIn("required></textarea>", self.text(self.client.get(PAGES["bulk"])))

    def test_legacy_campaign_detail_keeps_footer(self):
        now = timezone.now()
        old = BulkCampaign.objects.create(token="b" * 32, by=self.admin, created=now, subject="옛 안내", body="옛 본문", filter={},
                                          apps=0, n=0, status="done", updated=now)
        new = BulkCampaign.objects.create(token="c" * 32, by=self.admin, created=now, subject="새 안내", body="새 본문",
                                          filter={"plain": 1}, apps=0, n=0, status="done", updated=now)
        self.assertIn("옛 본문" + mailer.BULK_FOOTER, self.text(self.client.get(PAGES["bulk"] + f"?tab=detail&c={old.token}")))
        self.assertIn('<pre class="hpc-bulk-raw">새 본문</pre>', self.text(self.client.get(PAGES["bulk"] + f"?tab=detail&c={new.token}")))

    def test_preview_errors_and_missing_records(self):
        response = self.client.post(PAGES["bulk"], {"action": "hpc_bulk_preview", "round": "", "state": "selected", "subject": "제목", "body": "본문"})
        self.assertEqual(response.status_code, 400)
        self.assertIn("받을 신청을 하나 이상 골라 주세요.", self.text(response))
        self.assertIn("미리 보기 정보가 없습니다. 처음부터 다시 해 주세요.",
                      self.text(self.client.post(PAGES["bulk"], {"action": "hpc_bulk_send", "draft": "nope"})))
        self.assertIn("일괄 메일 기록을 찾을 수 없습니다.",
                      self.text(self.client.post(PAGES["bulk"], {"action": "hpc_bulk_cancel", "c": "0" * 32})))
        self.assertIn("미리 보기 정보가 없거나 기한(하루)이 지났습니다.", self.text(self.client.get(PAGES["bulk"] + "?tab=preview&draft=" + "0" * 32)))
        self.assertIn("아직 보낸 일괄 메일이 없습니다.", self.text(self.client.get(PAGES["bulk"] + "?tab=log")))


class NoticeLogTests(ManageBase):
    def test_rows(self):
        app = self.move(self.build("submitted"), "received")
        client = self.client_for(self.people["심사 담당"])
        page = self.text(client.get(PAGES["log"]))
        self.assertIn(f"<td>처리 상태 안내</td><td>{app.pk} / {app.version}</td><td>접수 확인</td><td>owner@example.org</td><td>발송 대기</td><td>0</td>",
                      page)
        with self.settings(EMAIL_BACKEND="django.core.mail.backends.dummy.EmailBackend"):
            pass
        mailer.run(timezone.now() + timedelta(seconds=1))
        page = self.text(client.get(PAGES["log"]))
        self.assertIn("<td>메일 시스템 접수 · 수신 미확인</td><td>1</td>", page)
        self.assertIn("메일 시스템 접수는 실제 수신함 도착을 의미하지 않습니다. 실패 시 최대 3회 시도합니다.", page)


class StaffFormTests(ManageBase):
    """신청현황 상세의 담당자 양식(lab.php 상세의 담당자 부분, decision-ui.php, app-settings.php hpc_staff_form, flow.php 정정)."""

    def detail(self, user, app):
        return self.text(self.client_for(user).get(f"/application-status/?view=detail&id={app.pk}"))

    def test_forms_by_role(self):
        app = self.build("submitted")
        selected = self.build("selected", project_no="PJ-FORM-SEL")
        self.act(self.owner, "correction_request", selected, correction_reason="가상 요청")
        for role, user in self.people.items():
            reviewer = role in ("심사 담당", "사이트 관리자", "superuser")
            with self.subTest(role=role):
                page = self.detail(user, app)
                self.assertEqual('name="op" value="transition"' in page, reviewer)
                self.assertEqual('name="op" value="staff"' in page, reviewer)
                self.assertEqual("내부 메모 (신청인에게 보이지 않음, 선택, 1,000자 이내)" in page, reviewer)
                page = self.detail(user, selected)
                self.assertEqual('name="op" value="correction_decide"' in page, role in ("사이트 관리자", "superuser"))
                self.assertEqual("처리를 기다리는 정정 요청이 있습니다(신청인 · " in page, reviewer)
        owner_page = self.detail(self.owner, app)
        for hidden in ('value="transition"', 'value="staff"', 'value="correction_decide"', "내부 메모"):
            self.assertNotIn(hidden, owner_page)

    def test_transition_form_markup(self):
        app = self.build("submitted")
        page = self.detail(self.people["심사 담당"], app)
        today = timezone.localdate().isoformat()
        self.assertNotIn("공문", page[page.index('<div class="portal-service">'):page.index("</main>")], "담당자 화면에도 공문 칸·문구가 없다(P030)")
        self.assertIn('<label for="next">', page)
        self.assertIn('<select name="next" id="next" required><option value="" selected disabled>선택하세요</option>'
                      '<option value="received">접수 확인</option><option value="needs_revision">보완 요청</option></select>', page)
        self.assertIn('<div class="hpc-reason-field"><label for="reason">처리 사유 (보완 요청·미선정은 꼭 고르기)</label><select name="reason" '
                      'id="reason"><option value="">고르지 않음 (보완 요청·미선정이 아닐 때)</option><optgroup label="보완 요청 사유" '
                      'data-state="needs_revision"><option value="서명·날인 누락">서명·날인 누락</option>', page)
        self.assertNotIn('<optgroup label="미선정 사유"', page, "제출 완료에서는 미선정으로 갈 수 없다")
        self.assertIn('<label for="note">신청인에게 보내는 메시지 (선택, 사유가 「기타」이면 꼭 적기, 1,000자 이내)</label><textarea name="note" '
                      'id="note" maxlength="1000" rows="4" aria-describedby="hpc-note-help"></textarea>', page)
        self.assertIn('<p id="hpc-memo-help">내부 메모는 관리자 화면과 센터 보관 자료에만 남고, 신청인 화면·메일·신청서 문서에는 나가지 않습니다.</p>', page)
        self.assertIn(f'<div class="hpc-revision-fields"><label for="revision_due">보완 제출 기한 (보완 요청일 때, 선택)</label><input type="date" '
                      f'id="revision_due" name="revision_due" min="{today}"><label for="revision_return">다시 제출한 뒤 돌아갈 단계 (보완 요청일 때)'
                      '</label><select id="revision_return" name="revision_return"><option value="submitted" selected>지금 단계(「제출 완료」)로 — '
                      "심사를 처음으로 되돌리지 않음</option></select></div>", page)
        self.assertNotIn("letter_confirm", page)
        review = self.build("review", project_no="PJ-FORM-REV")
        page = self.detail(self.people["심사 담당"], review)
        self.assertIn('<option value="submitted">제출 완료(접수 확인부터 다시)</option>', page)
        self.assertIn('<optgroup label="미선정 사유" data-state="rejected">', page)
        self.assertNotIn("hpc-letter-confirm", page)

    def test_withdraw_request_form_and_no_form_without_next_state(self):
        requested = self.build("withdraw_requested")
        page = self.detail(self.people["심사 담당"], requested)
        self.assertIn('<option value="withdrawn">철회 (철회 요청 확인)</option><option value="received">철회 요청 반려 → 접수 확인</option>', page)
        self.assertNotIn("hpc-reason-field", page)
        self.assertNotIn("hpc-revision-fields", page)
        for state in ("draft", "needs_revision", "selected", "withdrawn"):
            page = self.detail(self.people["심사 담당"], self.build(state, project_no=f"PJ-NONE-{state}"))
            self.assertNotIn('value="transition"', page, state)
            self.assertEqual('value="staff"' in page, state not in ("draft", "withdrawn"), state)

    def test_staff_value_form_markup_and_values(self):
        app = self.build("received", nodes="128", nodes_over_reason="가상 초과 사유")
        self.act(self.staff, "staff", app, alloc_nodes="64", alloc_disk="500", fee_final="paid", issued_account="issued_01",
                 official_doc_no="가상-2026-1")  # 옛 칸 이름은 받지 않는다(P030)
        page = self.detail(self.people["심사 담당"], app)
        self.assertIn('<h3 id="staff-values">담당자 확정 값 (관리자만 입력)</h3><p>신청인이 적은 예상 사용량과 따로 기록합니다. 신청 노드 수: '
                      "<strong>128</strong> — <strong>초과 요청</strong>(사유: 가상 초과 사유). 자동 승인하지 않으며, 선정하려면 배정 승인량(노드)을 "
                      "먼저 적어야 합니다. · 신청 디스크: <strong>100</strong> GB · 희망 계정명: tester01 / tester02</p>", page)
        self.assertIn('<input id="alloc_nodes" name="alloc_nodes" type="number" min="1" max="1000000" value="64">', page)
        self.assertIn('<input id="alloc_disk" name="alloc_disk" type="number" min="1" max="1000000" value="500">', page)
        self.assertIn("<option value=\"paid\"  selected='selected'>유상사용</option><option value=\"free\" >무상사용</option>", page)
        self.assertIn('name="issued_account" maxlength="32" pattern="[a-z0-9_]{5,32}" autocapitalize="off" autocomplete="off" '
                      'spellcheck="false" value="issued_01">', page)
        for gone in ("official_doc_no", "letter_received", "letter_field", "공문"):
            self.assertNotIn(gone, page[page.index('<h3 id="staff-values">'):page.index("<button>담당자 확정 값 저장</button>")])
        self.assertIn("<button>담당자 확정 값 저장</button></form>", page)

    def test_correction_forms(self):
        app = self.build("rejected")
        staff_page = self.detail(self.people["심사 담당"], app)
        self.assertIn('<details class="hpc-correction-request"><summary>결과 정정 요청</summary>', staff_page, "담당자도 정정을 요청할 수 있다")
        self.act(self.people["심사 담당"], "correction_request", app, correction_reason="담당자 요청 사유")
        page = self.detail(self.admin, app)
        self.assertIn("처리를 기다리는 정정 요청이 있습니다(담당자 · ", page)
        self.assertIn('<fieldset><legend>정정 요청 처리 (사이트 관리자)</legend><label class="inline"><input type="radio" name="decision" '
                      'value="approve" required> 승인 — 결과를 바꾸고 신청인에게 정정 안내</label><label class="inline"><input type="radio" '
                      'name="decision" value="decline"> 반려</label></fieldset><label for="correction_to">바꿀 결과 (승인일 때)</label>'
                      '<select id="correction_to" name="correction_to"><option value="selected">미선정 → 선정</option>'
                      '<option value="review">미선정 → 전문가 검토</option></select>', page)
        self.assertIn('<label for="correction_note">처리 사유 (신청인에게 보임, 필수, 1,000자 이내)</label>', page)
        self.assertNotIn("hpc-correction-decide", self.detail(self.people["심사 담당"], app))
        self.assertNotIn("hpc-correction-decide", self.detail(self.owner, app))

    def test_staff_list_shows_everything_with_filters_search_and_badges(self):
        mine = self.build("submitted", user=self.people["심사 담당"], project="담당자 본인 신청", project_no="PJ-MINE")
        other = self.build("selected", project="남의 선정 신청", project_no="PJ-OTHER")
        dup = self.build("submitted", user=self.other, project="남의 선정 신청", project_no="PJ-OTHER", nodes="200",
                         nodes_over_reason="가상 초과 사유")
        self.act(self.owner, "correction_request", other, correction_reason="가상")
        client = self.client_for(self.people["심사 담당"])
        page = self.text(client.get("/application-status/"))
        for app in (mine, other, dup):
            self.assertIn(f"view=detail&id={app.pk}", page)
        for badge in ('<span class="status-badge hpc-over-badge">초과 요청</span>', "확인 필요 · 같은 과제 다른 신청인 1건",
                      '<span class="status-badge hpc-correction-badge">정정 요청 대기</span>'):
            self.assertIn(badge, page)
        only_selected = self.text(client.get("/application-status/?state=selected"))
        self.assertIn(f"id={other.pk}", only_selected)
        self.assertNotIn(f"id={mine.pk}\"", only_selected)
        found = self.text(client.get("/application-status/?q=" + self.fresh(dup).receipt))
        self.assertIn(f"id={dup.pk}", found)
        self.assertNotIn(f"id={other.pk}\"", found)
        my_page = self.text(client.get("/my-page/"))
        self.assertIn("담당자 본인 신청", my_page)
        self.assertNotIn("남의 선정 신청", my_page, "마이페이지 목록은 담당자도 본인 것만")
        self.assertNotIn("정정 요청 대기", self.text(self.client_for(self.owner).get("/application-status/")))

    def test_notify_target_text_follows_receipt_mail_setting(self):
        app = self.build("draft")
        page = self.detail(self.owner, app)
        self.assertIn("지금은 제출 안내 메일을 보내지 않으며, 처리 상태가 바뀌면 이 주소로 안내합니다. 메일에는 신청서·첨부파일·비밀번호를 넣지 않습니다.", page)
        Setting.objects.create(key="notify_settings", value={"receipt_mail": True})
        page = self.detail(self.owner, app)
        self.assertIn("이 주소로 처리 상태 안내를 보냅니다. 제출하면 이 주소로 「제출 완료」 안내 메일이 갑니다. 메일에는 신청서·첨부파일·비밀번호를 넣지 않습니다.",
                      page)

    def test_confirm_script_for_final_results_is_in_the_page_script(self):
        from pathlib import Path

        script = (Path(__file__).resolve().parents[1] / "static" / "applications" / "portal-flow.js").read_text(encoding="utf-8")
        self.assertIn("if(['selected','rejected'].includes(n.value)&&!confirm('「'+label+'」(으)로 확정하면 신청인에게 결과 알림 메일이 갑니다. 진행할까요?'))return;",
                      script)
        for gone in ("letter_confirm", "공문 수신"):
            self.assertNotIn(gone, script)
