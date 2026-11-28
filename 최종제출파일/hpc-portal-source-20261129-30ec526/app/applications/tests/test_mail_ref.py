"""메일 본문 대조: 운영 PHP가 만든 제목·본문과 글자까지 같은지.

기준값 testdata/php-mail-ref/mail-ref.json은 `docker compose run --rm php-mail-ref`(docs/m4/php-ref/mailref.php)가 운영 소스의
hpc_notice_queue()·hpc_notice_send(), hpc_receipt_notice_queue()·hpc_receipt_notice_send(), hpc_digest_run(),
hpc_bulk_subject()·hpc_bulk_body()를 고치지 않고 돌려 만든다. 사례는 testdata/mail-cases.json(양쪽이 같은 파일을 읽는다).
여기서는 같은 사례를 새 사이트의 실제 경로(대기열에 넣기 → 대기열 행)로 만들어 견준다.
"""
import json
from datetime import datetime, timedelta

from django.test import TestCase, override_settings
from django.utils import timezone

from applications import config, mailer
from applications.models import Application, Digest, Mail, Setting

from .base import TESTDATA, member

CASES = json.loads((TESTDATA / "mail-cases.json").read_text(encoding="utf-8"))
REF = json.loads((TESTDATA / "php-mail-ref" / "mail-ref.json").read_text(encoding="utf-8"))


def moment(text):
    return timezone.make_aware(datetime.strptime(text, "%Y-%m-%d %H:%M:%S"))


def epoch(value):
    return datetime.fromtimestamp(value, tz=timezone.get_default_timezone())


@override_settings(HPC_SITE_URL=CASES["site"])
class MailReferenceTests(TestCase):
    def setUp(self):
        self.owner = member("applicant@example.org")

    def make(self, case, version=3):
        updated = moment(case.get("updated", "2026-11-24 10:00:00"))
        return Application.objects.create(pk=case["id"], owner=self.owner, state=case["state"], version=version, receipt=case["receipt"],
                                          data=case.get("data", {"project": "가상 과제"}), history=case.get("history", []),
                                          created=updated, updated=updated)

    def test_reference_is_not_silently_degraded(self):
        """기준값에 접수번호·과제명·두 가지 조사가 실제로 들어 있는지(가짜 함수 때문에 비어 버린 기준값을 막는다)."""
        blob = json.dumps(REF, ensure_ascii=False)
        for needle in ("HPC-DEMO-000012", "가상 과제 가", "(제목 없음)", "#31", "으로 변경되었습니다", "로 변경되었습니다",
                       "https://portal.example.org/application-status/?view=detail&id=12", "[슈퍼컴퓨팅센터·모의] "):
            self.assertIn(needle, blob)
        self.assertEqual({k: len(v) for k, v in REF.items()}, {k: len(CASES[k]) for k in ("status", "receipt", "digest", "bulk")})

    def test_status_and_correction_notice(self):
        for case in CASES["status"]:
            with self.subTest(case=case["name"]):
                Application.objects.all().delete()
                Mail.objects.all().delete()
                app = self.make(case)
                row = mailer.queue_status(app, case.get("correction"))
                expect = REF["status"][case["name"]]
                self.assertEqual(row.subject, expect["subject"])
                self.assertEqual(row.body, expect["body"])
                self.assertEqual((row.user_id, row.kind), (self.owner.pk, "correction" if "correction" in case else "status"))
                self.assertEqual(expect["to"], "applicant@example.org")

    def test_receipt_notice(self):
        Setting.objects.create(key="notify_settings", value={"receipt_mail": True})
        for case in CASES["receipt"]:
            with self.subTest(case=case["name"]):
                Application.objects.all().delete()
                Mail.objects.all().delete()
                row = mailer.queue_receipt(self.make(case))
                expect = REF["receipt"][case["name"]]
                self.assertEqual(row.subject, expect["subject"])
                self.assertEqual(row.body, expect["body"])

    def test_digest(self):
        for case in CASES["digest"]:
            with self.subTest(case=case["name"]):
                Application.objects.all().delete()
                Digest.objects.all().delete()
                Setting.objects.update_or_create(key="notify_settings", defaults={"value": {
                    "digest": True, "digest_to": case["to"], "digest_time": "09:00"}})
                config.set_digest_cursor(epoch(case["cursor"]))
                for row in case["apps"]:
                    self.make(row)
                self.assertEqual(mailer.digest_run(epoch(case["now"])), "queued")
                rows = list(Mail.objects.filter(kind="digest", digest__day=timezone.localtime(epoch(case["now"])).date()).order_by("pk"))
                expect = REF["digest"][case["name"]]
                # F7: PHP는 받는 주소 전부를 한 통에 넣었다. 새 사이트는 주소마다 한 통이고 제목·본문은 같다.
                self.assertEqual([r.to for r in rows], expect["to"])
                for row in rows:
                    self.assertEqual(row.subject, expect["subject"])
                    self.assertEqual(row.body, expect["body"])

    def test_bulk(self):
        for case in CASES["bulk"]:
            with self.subTest(case=case["name"]):
                expect = REF["bulk"][case["name"]]
                # P029 전 묶음(legacy)만 PHP 기준값과 같다. 새 묶음은 담당자가 쓴 그대로(머리말·꼬리말 없음).
                self.assertEqual(mailer.bulk_subject(case["subject"], case["person"], legacy=True), expect["subject"])
                self.assertEqual(mailer.bulk_body(case["body"], case["person"], legacy=True), expect["body"])
                self.assertEqual(mailer.MAIL_PREFIX + mailer.bulk_subject(case["subject"], case["person"]), expect["subject"])
                self.assertEqual(mailer.bulk_body(case["body"], case["person"]) + mailer.BULK_FOOTER, expect["body"])

    def test_josa_for_every_state_label(self):
        from applications import rules

        expect = {"submitted": "로", "received": "으로", "review": "로", "committee": "로", "selected": "으로", "rejected": "으로",
                  "needs_revision": "으로", "withdrawn": "로", "withdraw_requested": "으로", "draft": "으로", "amending": "으로"}
        self.assertEqual({s: mailer.josa_ro(rules.state_label(s)) for s in expect}, expect)

    def test_window_text_uses_seoul_time(self):
        self.assertEqual(mailer.kst(moment("2026-01-02 03:04:05") + timedelta(0)), "2026. 1. 2. 03:04")
