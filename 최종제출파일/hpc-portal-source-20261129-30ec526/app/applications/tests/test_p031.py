"""P031 보안 점검의 낮음 발견: 문서 변환 횟수 제한, 담당자 확정 값 동시 수정, 양식의 문서 형식 선언 검사."""
import os
import tempfile
from unittest import mock

from accounts.errors import Refused
from applications import mapped, service, views
from applications.models import Application

from accounts.tests.test_views import FrozenLimitClock

from .base import AppTestCase
from .test_templates_admin import rezip


class ConvertLimitTests(FrozenLimitClock, AppTestCase):
    def setUp(self):
        super().setUp()
        self.app = self.new_draft()
        handle, self.fake = tempfile.mkstemp(suffix=".pdf")
        os.write(handle, b"%PDF-1.7 fake")
        os.close(handle)
        self.addCleanup(os.remove, self.fake)

    def get(self, user, fmt):
        self.client.force_login(user)
        with mock.patch("applications.documents.document", return_value=self.fake):
            return self.client.get(f"/application-status/?view=download&id={self.app.pk}&format={fmt}")

    def test_member_conversions_are_limited_per_minute(self):
        codes = [self.get(self.owner, "pdf" if n % 2 else "hwp").status_code for n in range(views.CONVERT_PER_MINUTE + 1)]
        self.assertEqual(codes, [200] * views.CONVERT_PER_MINUTE + [400])
        self.assertContains(self.get(self.owner, "pdf"), views.NEW_CONVERT_LIMIT, status_code=400)
        self.assertEqual(self.get(self.owner, "hwpx").status_code, 200)   # 변환이 없는 HWPX는 세지 않는다
        self.client.force_login(self.owner)
        with mock.patch("applications.documents.sign_slots", return_value=[]):
            slots = self.client.get(f"/application-status/?view=signslots&id={self.app.pk}")
        self.assertEqual((slots.status_code, slots.json()["message"]), (429, views.NEW_CONVERT_LIMIT))

    def test_staff_are_not_limited(self):
        self.assertTrue(service.is_admin(self.staff))
        submitted = self.build("submitted")
        self.app = submitted
        codes = {self.get(self.staff, "pdf").status_code for _ in range(views.CONVERT_PER_MINUTE + 3)}
        self.assertEqual(codes, {200})


class StaffValuesConflictTests(AppTestCase):
    def test_second_staff_save_from_a_stale_screen_is_refused(self):
        app = self.build("submitted")
        self.assertIn('<input type="hidden" name="staff_at" value="">', self.detail(app))
        self.act(self.staff, "staff", app, alloc_nodes="4", staff_at="")
        saved = self.fresh(app).data["_staff"]["at"]
        with self.assertRaises(Refused) as caught:   # 다른 담당자가 같은 화면(고치기 전)에서 저장
            self.act(self.staff, "staff", app, alloc_nodes="9", staff_at="")
        self.assertEqual(caught.exception.message, service.NEW_STAFF_CHANGED)
        self.assertEqual(self.fresh(app).data["_staff"]["alloc_nodes"], 4)
        self.assertIn(f'<input type="hidden" name="staff_at" value="{saved}">', self.detail(app))
        self.act(self.staff, "staff", app, alloc_nodes="9", staff_at=saved)   # 새로 연 화면에서는 된다
        self.assertEqual(self.fresh(app).data["_staff"]["alloc_nodes"], 9)

    def detail(self, app):
        self.client.force_login(self.staff)
        return self.client.get(f"/application-status/?view=detail&id={app.pk}").content.decode()

    def test_purged_application_takes_no_staff_values(self):
        app = self.build("submitted")
        Application.objects.filter(pk=app.pk).update(data={**app.data, "_purged": True})
        with self.assertRaises(Refused) as caught:
            self.act(self.staff, "staff", app, alloc_nodes="4")
        self.assertIn("보관을 마치고", caught.exception.message)


class TemplateDtdTests(AppTestCase):
    def shape(self, blob):
        handle, path = tempfile.mkstemp(suffix=".hwpx")
        os.write(handle, blob)
        os.close(handle)
        self.addCleanup(os.remove, path)
        return mapped.hwpx_shape(path)

    def test_utf16_doctype_is_refused(self):
        bomb = '<?xml version="1.0" encoding="UTF-16"?><!DOCTYPE x [<!ENTITY e SYSTEM "file:///etc/passwd">]><x>&e;</x>'
        for codec in ("utf-8", "utf-16", "utf-16-le", "utf-16-be"):
            with self.subTest(codec=codec), self.assertRaises(mapped.TemplateError) as caught:
                self.shape(rezip(lambda name, blob: bomb.encode(codec) if name == "Contents/content.hpf" else blob))
            self.assertIn("DOCTYPE", str(caught.exception))
        self.assertTrue(self.shape(rezip(lambda name, blob: blob)))   # 손대지 않은 양식은 그대로 읽힌다
