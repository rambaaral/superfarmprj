"""자체 CSS·JS 주소의 ?v= (core/assets.py, 2026-11-29)."""
import re

from django.test import TestCase, override_settings

from core import assets, integrity


class AssetVersionTests(TestCase):
    def tearDown(self):
        assets.version.cache_clear()

    def test_own_css_and_js_carry_the_version_but_file_names_stay(self):
        assets.version.cache_clear()
        v = assets.version()
        self.assertRegex(v, r"^[0-9a-f]{10}$")
        html = self.client.get("/").content.decode()
        own = re.findall(r'(?:href|src)="(/static/[^"]+\.(?:css|js)[^"]*)"', html)
        self.assertTrue(own)
        for address in own:
            self.assertTrue(address.endswith("?v=" + v), address)   # 모든 자체 CSS·JS
        self.assertIn(f'href="/static/portal/base.css?v={v}"', html)
        # 파일 이름은 그대로 — 무결성 점검이 쓰는 「묶음 경로 → 공개 폴더 경로」도 그대로다
        self.assertEqual(integrity.static_target("core/static/portal/base.css"), "portal/base.css")

    def test_admin_screens_too(self):
        from applications.tests.base import role_member

        self.client.force_login(role_member("asset-admin@example.org", "사이트 관리자"))
        html = self.client.get("/manage/").content.decode()
        self.assertIn(f'href="/static/theme/admin.css?v={assets.version()}"', html)

    @override_settings(HPC_ASSET_VERSION="20261129a")
    def test_environment_value_wins(self):
        assets.version.cache_clear()
        self.assertEqual(assets.url("theme/portal.css"), "/static/theme/portal.css?v=20261129a")

    def test_version_follows_file_contents(self):
        from pathlib import Path
        import tempfile

        assets.version.cache_clear()
        with tempfile.TemporaryDirectory() as base:
            css = Path(base, "x", "static", "x.css")
            css.parent.mkdir(parents=True)
            css.write_text("a{color:red}")
            with self.settings(BASE_DIR=Path(base)):
                first = assets.version()
                assets.version.cache_clear()
                self.assertEqual(assets.version(), first)   # 같은 내용이면 같은 판
                css.write_text("a{color:blue}")
                assets.version.cache_clear()
                self.assertNotEqual(assets.version(), first)
