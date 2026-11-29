"""보안 점검 시험(2026-11-25 점검): 내용 보안 정책, 캐시 격리, 올리기 한도, ORM 입력, 압축 해제 금지, 정적 파일 규칙.

여기 시험은 「이런 코드가 새로 들어오지 않게」 막는 울타리다. 깨지면 규칙을 바꾸지 말고 들어온 코드를 본다.
"""
import io
import re
import tempfile
from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.test import TestCase, override_settings

from accounts.models import User
from core import pages

APP_DIR = Path(settings.BASE_DIR)


def source_files():
    """앱 코드(시험·마이그레이션 제외)."""
    for path in sorted(APP_DIR.rglob("*.py")):
        parts = path.relative_to(APP_DIR).parts
        if "tests" in parts or "migrations" in parts or parts[0] in ("media", "private") or path.name.startswith("test"):
            continue
        yield path


class CspTests(TestCase):
    def policy(self, value):
        return {part.split()[0]: part.split()[1:] for part in value.split("; ") if part}

    def test_report_only_by_default_with_nonce_and_no_eval(self):
        response = self.client.get("/")
        self.assertNotIn("Content-Security-Policy", response)
        header = response["Content-Security-Policy-Report-Only"]
        policy = self.policy(header)
        self.assertEqual(policy["default-src"], ["'self'"])
        self.assertEqual(policy["object-src"], ["'none'"])
        self.assertEqual(policy["base-uri"], ["'self'"])
        self.assertEqual(policy["form-action"], ["'self'"])
        self.assertEqual(policy["frame-ancestors"], ["'self'"])
        scripts = policy["script-src"]
        self.assertNotIn("'unsafe-eval'", scripts)
        self.assertNotIn("'unsafe-inline'", scripts)
        self.assertNotIn("'wasm-unsafe-eval'", scripts)   # WASM 컴파일은 두 화면에만(P031, 아래 시험)
        self.assertFalse([s for s in scripts if s.startswith("http")], "바깥 출처의 스크립트는 허용하지 않는다")
        nonce = [s for s in scripts if s.startswith("'nonce-")]
        self.assertEqual(len(nonce), 1)
        # 사이트의 하나뿐인 인라인 스크립트(화면 문구)가 같은 nonce를 달고 있다
        body = response.content.decode()
        self.assertIn(f'<script id="hpct-screen-texts" nonce="{nonce[0][7:-1]}">', body)

    def test_wasm_is_allowed_only_on_the_two_screens_that_use_it(self):
        """P031: WASM 컴파일 허용은 이용신청 작성 화면(신청서 미리보기)과 사용 모의에만 붙는다. 나머지 지시는 사이트 정책과 같다."""
        from django.conf import settings
        from django.core.checks import run_checks
        from django.test import override_settings

        staff = User.objects.create_user(username="w", email="w@example.org", password="x" * 20, is_staff=True, is_superuser=True)
        self.client.force_login(staff)
        base = self.policy(self.client.get("/")["Content-Security-Policy-Report-Only"])
        for url in ("/application/", "/usage-simulation/"):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200, url)
            policy = self.policy(response["Content-Security-Policy-Report-Only"])
            self.assertIn("'wasm-unsafe-eval'", policy["script-src"], url)
            self.assertNotIn("'unsafe-eval'", policy["script-src"], url)
            # 사용 모의는 xterm의 <style> 때문에 style-src도 다르다(2026-11-29, 아래 test_inline_style_only_where_needed)
            skip = ("script-src", "style-src") if url == "/usage-simulation/" else ("script-src",)
            same = lambda pol: {k: [s if not s.startswith("'nonce-") else "nonce" for s in v] for k, v in pol.items() if k not in skip}  # nonce는 요청마다 다르다
            self.assertEqual(same(policy), same(base), url)
        for url in ("/", "/faq/", "/qna/", "/ai-chatbot/", "/application-status/", "/application-training/", "/hpc-training/", "/manage/"):
            response = self.client.get(url, follow=True)
            header = response.get("Content-Security-Policy-Report-Only", "")
            self.assertTrue(header, url)
            self.assertNotIn("wasm-unsafe-eval", header, url)
        with override_settings(HPC_CSP_MODE="enforce", SECURE_CSP=settings.HPC_CSP_POLICY, SECURE_CSP_REPORT_ONLY={}):
            response = self.client.get("/usage-simulation/")
            self.assertIn("'wasm-unsafe-eval'", response["Content-Security-Policy"])
            self.assertNotIn("Content-Security-Policy-Report-Only", response)
            self.assertNotIn("wasm-unsafe-eval", self.client.get("/")["Content-Security-Policy"])
            with override_settings(DEBUG=False):
                self.assertNotIn("hpc.W010", [m.id for m in run_checks(include_deployment_checks=True)])
        with override_settings(DEBUG=False):   # 운영에서 막는 모드가 아니면 배치 점검이 알린다
            self.assertIn("hpc.W010", [m.id for m in run_checks(include_deployment_checks=True)])

    def test_inline_style_only_where_needed(self):
        """2026-11-29 CSS 정리 3단계: 사이트 정책의 style-src는 같은 사이트와 nonce만. 'unsafe-inline'은 사용 교육 본문(해시 고정 파일의
        style 속성)과 사용 모의(xterm <style>)에만 — 그 두 정책에는 nonce를 넣지 않는다(같이 적으면 브라우저가 'unsafe-inline'을 무시한다)."""
        staff = User.objects.create_user(username="st", email="st@example.org", password="x" * 20, is_staff=True, is_superuser=True)
        self.client.force_login(staff)
        loose = ("/usage-training/", "/usage-training/supercomputer/", "/usage-simulation/")
        for url in ("/", "/faq/", "/qna/", "/application/", "/application-status/", "/my-page/", "/manage/", "/manage/content/faq/") + loose:
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200, url)
            styles = self.policy(response["Content-Security-Policy-Report-Only"])["style-src"]
            if url in loose:
                self.assertEqual(styles, ["'self'", "'unsafe-inline'"], url)
            else:
                self.assertNotIn("'unsafe-inline'", styles, url)
                self.assertEqual(styles[0], "'self'", url)
                self.assertTrue(all(s == "'self'" or s.startswith("'nonce-") for s in styles), url)
                body = response.content.decode()
                self.assertNotRegex(body, r"<[a-z][^>]*\sstyle=", url)            # 템플릿·렌더러에 style 속성이 없다
                for tag in re.findall(r"<style\b[^>]*>", body):                     # <style>은 nonce가 있어야 적용된다(관리 화면 목록)
                    self.assertIn("nonce=", tag, url)

    def test_every_executable_inline_script_has_a_nonce(self):
        """실행되는 인라인 스크립트(src도 없고 JSON 자료도 아닌 것)는 nonce가 있어야 한다. 인라인 이벤트 속성은 쓰지 않는다."""
        staff = User.objects.create_user(username="s", email="s@example.org", password="x" * 20, is_staff=True, is_superuser=True)
        self.client.force_login(staff)
        for url in ("/", "/notices/", "/faq/", "/qna/", "/ai-chatbot/", "/my-page/", "/application/", "/application-status/",
                    "/manage/", "/manage/hpc/bulk-mail/", "/manage/hpc/operations/", "/application-training/", "/hpc-training/"):
            response = self.client.get(url, follow=True)
            body = response.content.decode()
            for tag in re.findall(r"<script\b[^>]*>", body):
                if " src=" in tag or 'type="application/json"' in tag or 'type="application/ld+json"' in tag:
                    continue
                self.assertIn(" nonce=", tag, f"{url}: {tag}")
            self.assertIsNone(re.search(r"<[^>]+\son(click|load|submit|change|error|input|focus)=", body), url)

    def test_two_nonces_differ_between_requests(self):
        first = self.client.get("/")["Content-Security-Policy-Report-Only"]
        second = self.client.get("/")["Content-Security-Policy-Report-Only"]
        self.assertNotEqual(re.search(r"nonce-[^']+", first).group(), re.search(r"nonce-[^']+", second).group())

    @override_settings(SECURE_CSP=settings.HPC_CSP_POLICY, SECURE_CSP_REPORT_ONLY={})
    def test_enforce_mode(self):
        response = self.client.get("/")
        self.assertIn("script-src 'self' 'nonce-", response["Content-Security-Policy"])
        self.assertNotIn("Content-Security-Policy-Report-Only", response)

    @override_settings(SECURE_CSP={}, SECURE_CSP_REPORT_ONLY={})
    def test_off_mode(self):
        response = self.client.get("/")
        self.assertNotIn("Content-Security-Policy", response)
        self.assertNotIn("Content-Security-Policy-Report-Only", response)
        self.assertIn('<script id="hpct-screen-texts"', response.content.decode())

    def test_join_screen_uses_the_site_policy(self):
        # 가입 화면만의 CSP(default-src 'none')는 2026-11-26 P026에서 뺐다 — 사이트 틀의 CSS·JS를 쓰므로 공통 정책을 받는다.
        response = self.client.get("/join/")
        # 그 뒤 같은 날 보강: 회원 화면 전용의 엄격한 정책(settings.HPC_AUTH_CSP_POLICY)을 받는다(accounts AuthScreenHeaderTests)
        self.assertIn("default-src 'none'", response["Content-Security-Policy-Report-Only"])
        self.assertIn("script-src 'self' 'nonce-", response["Content-Security-Policy-Report-Only"])


class CacheIsolationTests(TestCase):
    """회원·개인정보 화면은 어떤 캐시에도 남지 않는다(CVE-2026-113593 계열: 페이지 캐시를 아예 쓰지 않는다)."""

    def test_no_page_cache_anywhere(self):
        for name in settings.MIDDLEWARE:
            self.assertNotIn("cache", name.lower(), name)
        for path in source_files():
            text = path.read_text(encoding="utf-8")
            for banned in ("cache_page", "UpdateCacheMiddleware", "FetchFromCacheMiddleware"):
                if path.name == "tests_security.py":
                    continue
                self.assertNotIn(banned, text, f"{path}: {banned}")

    def assert_no_store(self, response, url):
        self.assertIn("no-store", response.get("Cache-Control", ""), url)
        self.assertNotIn("public", response.get("Cache-Control", ""), url)

    def test_private_routes_are_no_store_for_everyone(self):
        restricted = [page["url"] for page in pages.all_pages() if pages.restricted(page)]
        self.assertTrue(restricted)
        urls = ["/my-page/", "/join/", "/application/", "/application-status/", "/qna/", "/qna/?mod=editor", "/ai-chatbot/",
                "/withdrawal/", "/manage/", "/manage/hpc/", "/manage/hpc/operations/"] + restricted
        member = User.objects.create_user(username="m", email="m@example.org", password="x" * 20)
        staff = User.objects.create_user(username="s", email="s@example.org", password="x" * 20, is_staff=True, is_superuser=True)
        for who in (None, member, staff):
            self.client.logout()
            if who:
                self.client.force_login(who)
            for url in urls:
                self.assert_no_store(self.client.get(url), f"{url} ({who})")


class UploadLimitTests(TestCase):
    def test_limits_are_explicit(self):
        self.assertEqual(settings.DATA_UPLOAD_MAX_MEMORY_SIZE, 4 * 1024 * 1024)
        self.assertEqual(settings.FILE_UPLOAD_MAX_MEMORY_SIZE, 2621440)
        self.assertEqual(settings.DATA_UPLOAD_MAX_NUMBER_FILES, 10)
        self.assertLessEqual(settings.DATA_UPLOAD_MAX_NUMBER_FIELDS, 2000)
        from applications import config

        self.assertEqual((config.UPLOAD_MB_DEFAULT, config.UPLOAD_MB_CAP), (10, 10))

    def test_oversized_form_body_is_refused(self):
        response = self.client.post("/join/", {"email": "a" * (settings.DATA_UPLOAD_MAX_MEMORY_SIZE + 1)})
        self.assertEqual(response.status_code, 400)


class OrmInputTests(TestCase):
    """사용자 입력이 조회 조건·정렬에 그대로 들어가지 않는다(CVE-2025-64459, CVE-2026-1312 계열)."""

    def test_no_dynamic_lookup_from_request(self):
        patterns = [r"filter\(\*\*request", r"exclude\(\*\*request", r"Q\(\*\*request", r"\.(GET|POST)\.dict\(\)", r"\.extra\(",
                    r"objects\.raw\(", r"RawSQL\(", r"FilteredRelation\("]
        for path in source_files():
            text = path.read_text(encoding="utf-8")
            for pattern in patterns:
                self.assertIsNone(re.search(pattern, text), f"{path}: {pattern}")

    def test_order_by_takes_only_literals_or_the_qna_whitelist(self):
        allowed = {"order_by(*SORTS[sort][1])"}
        for path in source_files():
            for call in re.findall(r"order_by\([^)]*\)", path.read_text(encoding="utf-8")):
                if call in allowed or call == "order_by()":
                    continue
                self.assertRegex(call, r"\Aorder_by\(\s*(F\(|[\"'-])", f"{path}: {call}")

    def test_qna_ignores_unknown_sort_and_connector_keys(self):
        for query in ("sort=password", "sort=-author__password", "_connector=OR&_negated=1",
                      "target=author__password&keyword=x", "sort[]=a&keyword[$ne]=1"):
            self.assertEqual(self.client.get("/qna/?" + query).status_code, 200, query)

    def test_search_ignores_lookup_like_keys(self):
        self.assertEqual(self.client.get("/?s=x&_connector=OR&title__regex=.").status_code, 200)  # 옛 검색 주소 인자는 무시하고 홈(2026-11-29)


class ArchiveParserTests(TestCase):
    """올린 파일을 풀지 않는다. zipfile은 양식 읽기와 HWPX 구조 확인에만 쓴다."""

    def test_no_extraction_of_user_files(self):
        for path in source_files():
            text = path.read_text(encoding="utf-8")
            for banned in ("import tarfile", "extractall(", "shutil.unpack_archive", ".extract(", "pickle.load", "yaml.load("):
                self.assertNotIn(banned, text, f"{path}: {banned}")
            if "zipfile" in text:
                # mapped.py는 신청서 양식 파일(저장소의 것, 또는 사이트 관리자가 올려 검사를 거친 것)을 읽는다. 풀어 쓰지 않는다.
                self.assertIn(path.name, ("hwpx.py", "uploads.py", "mapped.py"), path)

    def test_no_shell_execution(self):
        for path in source_files():
            text = path.read_text(encoding="utf-8")
            for banned in ("shell=True", "os.system(", "os.popen("):
                self.assertNotIn(banned, text, f"{path}: {banned}")


class StaticHeadersCommandTests(TestCase):
    def run_command(self, static_root, runtime=""):
        out = io.StringIO()
        with self.settings(STATIC_ROOT=static_root, HPC_RUNTIME_DIR=runtime):
            call_command("hpc_static_headers", stdout=out)
        return out.getvalue()

    def test_writes_rules_without_setifempty(self):
        with tempfile.TemporaryDirectory() as root:
            static = Path(root, "static")
            runtime = Path(root, "hpc-runtime", "v1")
            static.mkdir()
            runtime.mkdir(parents=True)
            (runtime / ".htaccess").write_text("# 묶음의 것\n", encoding="utf-8")
            out = self.run_command(static, str(runtime))
            self.assertIn("static: written", out)
            self.assertIn("runtime: written", out)
            rules = (static / ".htaccess").read_text(encoding="utf-8")
            self.assertIn('Header always set Cache-Control "public, max-age=3600"', rules)
            self.assertIn('<FilesMatch "\\.woff2$">', rules)
            self.assertIn("immutable", rules)
            self.assertIn('Header always set X-Content-Type-Options "nosniff"', rules)
            parent = (runtime.parent / ".htaccess").read_text(encoding="utf-8")
            self.assertIn("max-age=604800", parent)
            for text in (rules, parent):
                self.assertNotIn("setifempty", text.lower())
                self.assertNotRegex(text, r"(?m)^Header set ")
            self.assertEqual((runtime / ".htaccess").read_text(encoding="utf-8"), "# 묶음의 것\n", "묶음 안의 파일은 건드리지 않는다")
            self.assertIn("static: written", self.run_command(static, str(runtime)), "자기가 쓴 파일은 다시 쓴다")

    def test_keeps_foreign_file_and_reports_missing_folder(self):
        with tempfile.TemporaryDirectory() as root:
            static = Path(root, "static")
            static.mkdir()
            (static / ".htaccess").write_text("# 호스팅이 쓴 것\n", encoding="utf-8")
            out = self.run_command(static)
            self.assertIn("static: kept", out)
            self.assertIn("runtime: 건너뜀", out)
            self.assertEqual((static / ".htaccess").read_text(encoding="utf-8"), "# 호스팅이 쓴 것\n")
            self.assertIn("static: missing", self.run_command(Path(root, "none")))


class MethodAndCacheHeaderTests(TestCase):
    """2026-11-26 보안 점검 리포트: TRACE·OPTIONS 에 홈 화면이 200으로 나갔고, 공개 화면에 Cache-Control 이 없었다."""

    def test_only_get_head_post_reach_views(self):
        for method in ("TRACE", "OPTIONS", "PUT", "DELETE", "PATCH", "CONNECT", "PROPFIND"):
            for url in ("/", "/my-page/", "/manage/", "/ai-chatbot/api/", "/no-such-page/"):
                response = self.client.generic(method, url)
                self.assertEqual(response.status_code, 405, f"{method} {url}")
                self.assertEqual(response.headers["Allow"], "GET, HEAD, POST")
                self.assertEqual(response.headers["Cache-Control"], "no-store")
                self.assertEqual(response.content, b"")
                self.assertEqual(response.headers["X-Frame-Options"], "SAMEORIGIN")  # 보안 머리글은 405 에도 붙는다

    def test_normal_methods_still_work(self):
        self.assertEqual(self.client.get("/").status_code, 200)
        self.assertEqual(self.client.head("/").status_code, 200)
        self.assertEqual(self.client.get("/healthz").status_code, 200)
        self.assertNotEqual(self.client.post("/my-page/", {}).status_code, 405)

    def test_public_html_gets_no_cache_and_private_pages_keep_no_store(self):
        for url in ("/", "/center/", "/faq/", "/no-such-page/"):
            response = self.client.get(url)
            self.assertEqual(response.headers.get("Cache-Control"), "no-cache", url)
        for url in ("/my-page/", "/join/", "/password-reset/"):
            self.assertIn("no-store", self.client.get(url).headers["Cache-Control"], url)
        self.assertIn("no-store", self.client.get("/manage/").headers["Cache-Control"])  # 로그인으로 보내는 302

    def test_non_html_responses_are_left_alone(self):
        response = self.client.get("/robots.txt")
        self.assertTrue(response.headers["Content-Type"].startswith("text/plain"))
        self.assertNotEqual(response.headers.get("Cache-Control"), "no-cache")
