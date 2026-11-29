"""글(M6) 시험: HTML 거르기, 그림 검사, 관리 권한, 공지·FAQ·홈·검색 화면. 자료는 모두 가상 자료다."""
import json
import re
import shutil
import struct
import tempfile
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from applications.tests.base import member, role_member
from content import html, images, seed
from content.models import DRAFT, PUBLISH, Banner, Event, Faq, FaqCategory, Image, Notice, make_slug
from core import texts

KST = ZoneInfo("Asia/Seoul")
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + struct.pack(">II", 640, 360) + b"\x08\x02\x00\x00\x00" + b"\x00" * 40
GIF = b"GIF89a" + struct.pack("<HH", 12, 7) + b"\x00" * 30
SVG = b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"></svg>'


class MediaTestCase(TestCase):
    """올린 그림은 시험마다 임시 미디어 폴더에 둔다."""

    def setUp(self):
        super().setUp()
        self.media = tempfile.mkdtemp(prefix="hpc-test-media-")
        self.enterContext(self.settings(MEDIA_ROOT=self.media))
        self.addCleanup(shutil.rmtree, self.media, True)


def notice(title="가상 공지", body="<p>가상 본문</p>", status=PUBLISH, days_ago=0, **more):
    return Notice.objects.create(title=title, body=body, status=status, published_at=timezone.now() - timedelta(days=days_ago), **more)


# ── HTML 거르기 ─────────────────────────────────────────────────────────

class CleanTests(SimpleTestCase):
    def test_script_and_dangerous_elements_are_removed_with_content(self):
        for source in ("<p>앞</p><script>alert(1)</script><p>뒤</p>", "<p>앞</p><SCRIPT src=//x.example.org/a.js></SCRIPT><p>뒤</p>",
                       "<p>앞</p><style>p{color:red}</style><p>뒤</p>", '<p>앞</p><iframe srcdoc="<script>alert(1)</script>"></iframe><p>뒤</p>',
                       '<p>앞</p><svg onload="alert(1)"><circle/></svg><p>뒤</p>', "<p>앞</p><object data=x></object><embed src=x><p>뒤</p>",
                       '<p>앞</p><form action="/x"><input name=a><button>가</button></form><p>뒤</p>',
                       "<p>앞</p><math><mi>x</mi></math><p>뒤</p>", '<p>앞</p><meta http-equiv="refresh" content="0;url=//x"><p>뒤</p>'):
            out = html.clean(source)
            self.assertEqual(out, "<p>앞</p><p>뒤</p>", source)

    def test_event_attributes_are_removed(self):
        out = html.clean('<p onclick="alert(1)" ONMOUSEOVER="x()" class="a">글</p><img src="/media/a.png" onerror="alert(1)" alt="그림">'
                         '<a href="/faq/" onfocus="x()">링크</a>')
        self.assertNotRegex(out.lower(), r"\bon[a-z]+\s*=")
        self.assertIn('<p class="a">글</p>', out)
        self.assertIn('src="/media/a.png"', out)
        self.assertIn('<a href="/faq/">링크</a>', out)

    def test_javascript_and_data_urls_are_removed(self):
        for href in ("javascript:alert(1)", "JaVaScRiPt:alert(1)", " javascript:alert(1)", "jav&#x09;ascript:alert(1)",
                     "jav\tascript:alert(1)", "java\nscript:alert(1)", "&#106;avascript:alert(1)", "vbscript:msgbox(1)",
                     "data:text/html,<script>alert(1)</script>", "\x01javascript:alert(1)", "javascript&colon;alert(1)"):
            out = html.clean(f'<a href="{href}">링크</a>')
            self.assertEqual(out, "<a>링크</a>", href)
        for src in ("javascript:alert(1)", "data:image/svg+xml,<svg onload=alert(1)>", "data:image/png;base64,AAAA"):
            self.assertEqual(html.clean(f'<img src="{src}" alt="그림">'), '<img alt="그림">', src)

    def test_safe_links_are_kept(self):
        for href in ("https://example.org/a?b=1", "http://example.org/", "mailto:help@example.org", "tel:063-000-0000", "/notices/?notice_id=80",
                     "#faq-174", "?notice_page=2"):
            self.assertIn(f'href="{html.html_lib.escape(href)}"', html.clean(f'<a href="{href}">링크</a>'), href)

    def test_style_attribute_is_dropped(self):
        # 운영 CSP는 style 속성을 적용하지 않으므로 저장할 때 지운다(P033). 모양은 클래스로
        self.assertEqual(html.clean('<td style="text-align:center;width:120px" class="has-text-align-center">칸</td>'),
                         '<td class="has-text-align-center">칸</td>')
        self.assertEqual(html.clean('<p STYLE="behavior:url(x.htc)">글</p>'), "<p>글</p>")

    def test_unknown_elements_are_unwrapped_and_comments_dropped(self):
        self.assertEqual(html.clean("<p>가<blink>나</blink>다<!-- 주석 --></p><custom-el>라</custom-el>"), "<p>가나다</p>라")

    def test_target_blank_gets_noopener(self):
        self.assertEqual(html.clean('<a href="https://example.org/" target="_blank">바깥</a>'),
                         '<a href="https://example.org/" target="_blank" rel="noopener noreferrer">바깥</a>')

    def test_editor_markup_survives(self):
        source = ('<p><strong>굵게</strong> <em>기울임</em><br>줄</p><ul><li>하나</li></ul><table><thead><tr><th scope="col">머리</th></tr></thead>'
                  '<tbody><tr><td colspan="2">칸</td></tr></tbody></table><h2 class="hpc-block-heading">제목</h2>')
        self.assertEqual(html.clean(source), source)

    def test_plain_text_is_untouched(self):
        text = "접수기간: 2026. 10. 1. ~ 10. 31.\r\n둘째 줄"
        self.assertEqual(html.clean(text), text)

    def test_autop_and_strip_tags_and_excerpt(self):
        self.assertEqual(html.autop("첫 문단\n둘째 줄\n\n둘째 문단"), "<p>첫 문단<br />\n둘째 줄</p>\n<p>둘째 문단</p>")
        self.assertEqual(html.autop("<p>이미 문단</p>"), "<p>이미 문단</p>")
        self.assertEqual(html.strip_tags("<p>가 &amp; 나</p><script>x</script><style>y</style>"), "가 & 나")
        self.assertEqual(html.excerpt_words(" ".join(str(n) for n in range(50)), 40), " ".join(str(n) for n in range(40)) + "…")
        self.assertEqual(html.excerpt_words("짧은 글", 40), "짧은 글")


class ModelCleanTests(TestCase):
    def test_bodies_are_cleaned_on_every_save(self):
        bad = '<p onclick="x()">글</p><script>alert(1)</script><a href="javascript:alert(1)">링크</a>'
        clean = "<p>글</p><a>링크</a>"
        n = notice(body=bad)
        f = Faq.objects.create(title="가상 질문", body=bad)
        e = Event.objects.create(title="가상 일정", body=bad, start=date(2026, 11, 1), end=date(2026, 11, 2))
        for obj in (n, f, e):
            obj.refresh_from_db()
            self.assertEqual(obj.body, clean)
        Notice.objects.filter(pk=n.pk).update(body=bad)  # 거르지 않은 값이 DB에 있어도 다시 저장하면 걸러진다
        n.refresh_from_db()
        n.save()
        n.refresh_from_db()
        self.assertEqual(n.body, clean)

    def test_event_dates_and_banner_rules(self):
        with self.assertRaisesMessage(ValidationError, "시작일과 종료일을 확인하세요. 종료일은 시작일보다 빠를 수 없습니다."):
            Event(title="가상", start=date(2026, 11, 2), end=date(2026, 11, 1)).full_clean()
        Event(title="하루 일정", start=date(2026, 11, 2), end=date(2026, 11, 2)).full_clean()
        with self.assertRaisesMessage(ValidationError, "공개된 공지사항과 특성 이미지를 모두 지정해 주세요."):
            Banner(title="가상", status=PUBLISH).full_clean()
        Banner(title="초안은 비워 둘 수 있다", status=DRAFT).full_clean()

    def test_slug(self):
        self.assertEqual(make_slug("신청은 어떤 순서로 진행하나요?"), "신청은-어떤-순서로-진행하나요")
        self.assertEqual(make_slug("  VPN·OTP 인증 (2차)  "), "vpnotp-인증-2차")


# ── 그림 ────────────────────────────────────────────────────────────────

class ImageTests(SimpleTestCase):
    def test_sniff_and_size(self):
        self.assertEqual((images.sniff(PNG), images.size(PNG)), ("png", (640, 360)))
        self.assertEqual((images.sniff(GIF), images.size(GIF)), ("gif", (12, 7)))
        self.assertEqual(images.sniff(SVG), "")
        self.assertEqual(images.sniff(b"%PDF-1.4"), "")

    def test_seed_images_have_sizes(self):
        files = sorted((seed.SEED_DIR / "uploads").rglob("*.webp"))
        self.assertEqual(len(files), 10)
        for file in files:
            width, height = images.size(file.read_bytes())
            self.assertGreater(width, 0, file.name)
            match = re.search(r"-(\d+)x(\d+)\.webp$", file.name)
            if match:
                self.assertEqual((width, height), (int(match.group(1)), int(match.group(2))), file.name)

    def test_validate_upload(self):
        self.assertEqual(images.validate_upload(SimpleUploadedFile("a.png", PNG)), ("png", 640, 360))
        for name, data in (("a.svg", SVG), ("a.png", SVG), ("a.jpg", PNG), ("a.html", b"<html>"), ("a.png", b"")):
            with self.assertRaisesMessage(ValidationError, images.BAD_TYPE):
                images.validate_upload(SimpleUploadedFile(name, data))
        big = SimpleUploadedFile("a.png", PNG + b"\x00" * images.MAX_BYTES)
        with self.assertRaisesMessage(ValidationError, images.BAD_SIZE):
            images.validate_upload(big)


# ── 관리 화면 권한 ───────────────────────────────────────────────────────

class AdminPermissionTests(MediaTestCase):
    MODELS = ("notice", "event", "banner", "faq", "faqcategory", "image")  # faqcategory: 2026-11-26 사이트 보완 2번

    def setUp(self):
        super().setUp()
        self.people = {
            "회원": member("member@example.org"),
            "심사 담당": role_member("reviewer@example.org", "심사 담당"),
            "내용 담당": role_member("content@example.org", "내용 담당"),
            "사이트 관리자": role_member("admin@example.org", "사이트 관리자"),
            "최고 관리자": member("root@example.org", is_staff=True),
        }
        plain = member("plain-staff@example.org", verified=False)
        plain.is_staff = True
        plain.save()
        self.people["그룹 없는 담당자 계정"] = plain

    def test_who_reaches_the_content_screens(self):
        allowed = {"내용 담당", "사이트 관리자", "최고 관리자"}
        self.assertEqual(self.client.get("/manage/content/notice/").status_code, 302)  # 비로그인은 로그인으로
        for who, user in self.people.items():
            self.client.force_login(user)
            for model in self.MODELS:
                for url in (f"/manage/content/{model}/", f"/manage/content/{model}/add/"):
                    code = self.client.get(url).status_code
                    if who in allowed:
                        self.assertEqual(code, 200, (who, url))
                    elif who == "회원":
                        self.assertEqual(code, 302, (who, url))  # 담당자가 아니면 관리 화면 밖으로
                    else:
                        self.assertEqual(code, 403, (who, url))
            # 권한 없는 사람은 만들기 요청을 보내도 아무것도 생기지 않는다
            response = self.client.post("/manage/content/notice/add/", {"title": f"{who}의 가상 공지", "body": "", "status": PUBLISH,
                                                                        "published_at_0": "2026-11-24", "published_at_1": "09:00:00"})
            self.assertEqual(Notice.objects.filter(title=f"{who}의 가상 공지").exists(), who in allowed, who)
            self.assertEqual(response.status_code, 302 if who in allowed or who == "회원" else 403, who)

    def test_content_editor_has_exactly_the_content_and_qna_permissions(self):
        perms = self.people["내용 담당"].get_all_permissions()
        self.assertEqual(perms, {f"content.{a}_{m}" for m in self.MODELS for a in ("add", "change", "delete", "view")}
                         | {"qna.change_question", "qna.view_question"}
                         | {f"forum.{a}_{m}" for m in ("forumpost", "forumcomment") for a in ("change", "delete", "view")})  # P019
        self.assertFalse(self.people["심사 담당"].get_all_permissions())
        self.assertTrue(perms <= self.people["사이트 관리자"].get_all_permissions())

    def test_editor_creates_and_changes_content_and_bodies_are_cleaned(self):
        self.client.force_login(self.people["내용 담당"])
        post = self.client.post
        r = post("/manage/content/notice/add/", {"title": "가상 공지", "body": '<p onclick="x()">본문</p><script>alert(1)</script>',
                                                 "status": PUBLISH, "published_at_0": "2026-11-24", "published_at_1": "09:00:00"})
        self.assertEqual(r.status_code, 302)
        n = Notice.objects.get(title="가상 공지")
        self.assertEqual(n.body, "<p>본문</p>")
        r = post(f"/manage/content/notice/{n.pk}/change/", {"title": "고친 가상 공지", "body": "<p>고친 본문</p>", "status": DRAFT,
                                                            "published_at_0": "2026-11-24", "published_at_1": "09:00:00"})
        self.assertEqual(r.status_code, 302)
        n.refresh_from_db()
        self.assertEqual((n.title, n.status), ("고친 가상 공지", DRAFT))
        # 일정: 종료일이 시작일보다 빠르면 저장되지 않고 지금 사이트의 문구가 나온다
        r = post("/manage/content/event/add/", {"title": "가상 일정", "body": "", "start": "2026-11-10", "end": "2026-11-09", "status": PUBLISH})
        self.assertContains(r, "시작일과 종료일을 확인하세요. 종료일은 시작일보다 빠를 수 없습니다.")
        self.assertFalse(Event.objects.exists())
        r = post("/manage/content/event/add/", {"title": "가상 일정", "body": "설명", "start": "2026-11-10", "end": "2026-11-11", "status": PUBLISH})
        self.assertEqual(r.status_code, 302)
        g1 = FaqCategory.objects.get(key="wp:g1")
        r = post("/manage/content/faq/add/", {"title": "가상 질문", "body": "<p>답</p>", "category": g1.pk, "note": "확인 필요", "order": "3", "status": PUBLISH})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(Faq.objects.get().category, g1)
        r = post("/manage/content/faq/add/", {"title": "가상 질문 2", "body": "", "category": "999999", "note": "", "order": "0", "status": PUBLISH})
        self.assertEqual(r.status_code, 200)  # 목록에 없는 분류는 거절
        self.assertEqual(Faq.objects.count(), 1)

    def test_banner_and_body_image_uploads(self):
        self.client.force_login(self.people["내용 담당"])
        n = notice()
        # 그림 없이 공개로 저장하면 거절(지금 사이트의 문구)
        r = self.client.post("/manage/content/banner/add/", {"title": "가상 알림판", "notice": n.pk, "order": "0", "status": PUBLISH})
        self.assertContains(r, "공개된 공지사항과 특성 이미지를 모두 지정해 주세요.")
        # 그림이 아닌 파일은 거절
        r = self.client.post("/manage/content/banner/add/", {"title": "가상 알림판", "notice": n.pk, "order": "0", "status": PUBLISH,
                                                              "image": SimpleUploadedFile("x.png", SVG)})
        self.assertContains(r, images.BAD_TYPE)
        self.assertFalse(Banner.objects.exists())
        r = self.client.post("/manage/content/banner/add/", {"title": "가상 알림판", "notice": n.pk, "order": "0", "status": PUBLISH,
                                                              "image": SimpleUploadedFile("내 그림.png", PNG)})
        self.assertEqual(r.status_code, 302)
        banner = Banner.objects.get()
        self.assertRegex(banner.image.name, r"^uploads/\d{4}/\d{2}/[0-9a-f]{24}\.png$")  # 올린 파일 이름은 주소에 쓰지 않는다
        self.assertEqual((banner.width, banner.height, banner.variants), (640, 360, []))
        got = self.client.get("/media/" + banner.image.name)
        self.assertEqual((got.status_code, got["Content-Type"], b"".join(got.streaming_content)), (200, "image/png", PNG))
        # 홈: 올린 그림은 원본 하나만 낸다(srcset 없음)
        home = self.client.get("/").content.decode()
        self.assertIn(f'<a class="hpcc-slide" hidden href="/notices/?notice_id={n.pk}"><img decoding="async" width="640" height="360" '
                      f'src="/media/{banner.image.name}" class="attachment-large size-large" alt="가상 알림판" loading="lazy" /></a>', home)
        # 본문 그림
        r = self.client.post("/manage/content/image/add/", {"title": "본문 그림", "file": SimpleUploadedFile("a.gif", GIF)})
        self.assertEqual(r.status_code, 302)
        image = Image.objects.get()
        self.assertEqual((image.width, image.height), (12, 7))
        self.assertContains(self.client.get("/manage/content/image/"), "/media/" + image.file.name)
        r = self.client.post("/manage/content/image/add/", {"title": "나쁜 파일", "file": SimpleUploadedFile("a.svg", SVG)})
        self.assertContains(r, images.BAD_TYPE)

    def test_media_view_serves_only_images(self):
        from pathlib import Path

        root = Path(self.media)
        (root / "uploads").mkdir()
        (root / "uploads" / "a.png").write_bytes(PNG)
        (root / "uploads" / "a.html").write_text("<script>alert(1)</script>")
        (root / "uploads" / "a.svg").write_bytes(SVG)
        self.assertEqual(self.client.get("/media/uploads/a.png").status_code, 200)
        # 옮겨 온 공지의 첨부 PDF(한글 이름)도 내려 준다. 올리기에서는 여전히 그림만 받는다.
        (root / "uploads" / "공문 2027.pdf").write_bytes(b"%PDF-1.4")
        got = self.client.get("/media/uploads/%EA%B3%B5%EB%AC%B8%202027.pdf")
        self.assertEqual((got.status_code, got["Content-Type"]), (200, "application/pdf"))
        from content import files
        self.assertTrue(files.upload_name("x.pdf").endswith(".bin"))
        for path in ("/media/uploads/a.html", "/media/uploads/a.svg", "/media/uploads/none.png", "/media/../config/settings.py",
                     "/media/uploads/%2e%2e/%2e%2e/manage.py", "/media/"):
            self.assertEqual(self.client.get(path).status_code, 404, path)
        self.assertEqual(self.client.post("/media/uploads/a.png").status_code, 405)

    def test_links_for_editors(self):
        notice()
        for who, shown in (("내용 담당", True), ("사이트 관리자", True), ("심사 담당", False), ("회원", False)):
            self.client.force_login(self.people[who])
            self.assertEqual("/manage/content/notice/add/" in self.client.get("/notices/").content.decode(), shown, who)
            self.assertEqual('<a href="/manage/content/event/">일정 관리 →</a>' in self.client.get("/").content.decode(), shown, who)
        self.client.logout()
        self.assertNotIn("/manage/content/", self.client.get("/").content.decode() + self.client.get("/notices/").content.decode())


# ── 공지 ────────────────────────────────────────────────────────────────

class NoticeTests(TestCase):
    def test_list_shows_published_newest_first_ten_per_page(self):
        for i in range(12):
            notice(title=f"가상 공지 {i:02d}", days_ago=i)
        notice(title="가상 초안", status=DRAFT)
        html1 = self.client.get("/notices/").content.decode()
        titles = re.findall(r"<li><a href=\"/notices/\?notice_id=\d+\"><span>(.*?)</span><time>\d{4}\.\d{2}\.\d{2}</time></a></li>", html1)
        self.assertEqual(titles, [f"가상 공지 {i:02d}" for i in range(10)])
        self.assertNotIn("가상 초안", html1)
        self.assertIn('<nav class="pagination" aria-label="공지사항 페이지"><span aria-current="page" class="page-numbers current">1</span>\n'
                      '<a class="page-numbers" href="/notices/?notice_page=2">2</a>\n'
                      '<a class="next page-numbers" href="/notices/?notice_page=2">다음 »</a></nav>', html1)
        html2 = self.client.get("/notices/?notice_page=2").content.decode()
        self.assertEqual(re.findall(r"<span>(가상 공지 \d\d)</span>", html2), ["가상 공지 10", "가상 공지 11"])
        self.assertIn("<title>공지사항 - 슈퍼컴퓨팅센터</title>", html1)

    def test_empty_list_and_no_pagination(self):
        page = self.client.get("/notices/").content.decode()
        self.assertIn('<ul class="hpcc-notice-list"><li class="hpcc-empty">등록된 공지사항이 없습니다.</li></ul>', page)
        self.assertNotIn('class="pagination"', page)

    def test_detail(self):
        n = notice(title="가상 <공지>", body="<p>본문 &amp; 내용</p>")
        when = timezone.localtime(n.published_at).strftime("%Y.%m.%d")
        page = self.client.get(n.url).content.decode()
        self.assertIn(f'<article class="hpcc-notice"><h2>가상 &lt;공지&gt;</h2><p class="hpcc-date">{when}</p><div class="hpcc-content">'
                      "<p>본문 &amp; 내용</p>\n</div></article>"
                      '<a class="button secondary" href="/notices/">공지사항 목록</a>', page)
        self.assertIn("<title>가상 &lt;공지&gt; - 슈퍼컴퓨팅센터</title>", page)
        self.assertIn('<meta name="description" content="본문 &amp; 내용">', page)

    def test_draft_or_missing_detail_says_not_found(self):
        draft = notice(title="비공개 가상 공지", status=DRAFT)
        for url in (draft.url, "/notices/?notice_id=999999", "/notices/?notice_id=abc' OR 1=1"):
            page = self.client.get(url).content.decode()
            if "notice_id=abc" in url:
                self.assertIn('<ul class="hpcc-notice-list">', page)  # 숫자가 아니면 목록
                continue
            self.assertIn("<p>공개된 공지사항을 찾을 수 없습니다.</p>", page)
            self.assertNotIn("비공개 가상 공지", page)
            self.assertIn("<title>공지사항 - 슈퍼컴퓨팅센터</title>", page)


# ── 홈 ──────────────────────────────────────────────────────────────────

class FaqLandmarkTests(TestCase):
    def test_help_box_has_its_own_name(self):
        """왼쪽 메뉴와 도움말 상자가 둘 다 이름 없는 aside였다(QA 2026-11-26: 랜드마크 이름 겹침)."""
        page = self.client.get("/faq/").content.decode()
        self.assertIn('hfaq-page-text is-layout-flow" aria-label="추가 문의 안내">', page)


class DescriptionTests(SimpleTestCase):
    """설명 메타에 쓰는 글자(QA 2026-11-26): 문단 사이는 띄우고, 글자 속 요소는 붙여 둔다."""

    def test_blocks_are_spaced_and_inline_tags_are_not(self):
        from content.views import description_from

        self.assertEqual(description_from("<p>첫 문단입니다.</p><p>둘째 문단</p><ul><li>하나</li><li>둘</li></ul>"), "첫 문단입니다. 둘째 문단 하나 둘")
        self.assertEqual(description_from('<p><a href="/a/">신청서</a>를 <strong>내</strong>면 됩니다.</p>'), "신청서를 내면 됩니다.")
        self.assertEqual(description_from("첫 줄<br>둘째 줄<br />셋째"), "첫 줄 둘째 줄 셋째")
        self.assertEqual(description_from("가" * 151), "가" * 150 + "…")
        self.assertEqual(description_from(""), "")


class HomeModelTests(MediaTestCase):
    def test_seed_is_repeatable_and_matches_the_old_fixture(self):
        first = seed.run()
        second = seed.run()
        self.assertEqual(first, second)
        self.assertEqual(first, {"notices": 2, "events": 3, "banners": 2, "faqs": 31})
        page = self.client.get("/").content.decode()
        self.assertIn('<ul class="hpcc-notice-list"><li><a href="/notices/?notice_id=80"><span>슈퍼컴퓨터 전문가 양성 교육 안내</span>'
                      '<time>2026.10.08</time></a></li><li><a href="/notices/?notice_id=72"><span>2027 상반기 농촌진흥청 초고성능컴퓨터 활용 '
                      "수요조사 안내</span><time>2026.10.01</time></a></li></ul>", page)
        slides = re.findall(r'<a class="hpcc-slide" hidden href="([^"]+)"><img decoding="async" width="1024" height="576" src="([^"]+)" '
                            r'class="attachment-large size-large" alt="([^"]+)" loading="lazy" srcset="([^"]+)" sizes="auto, \(max-width: 1024px\) 100vw, 1024px" /></a>', page)
        self.assertEqual([(s[0], s[2]) for s in slides], [("/notices/?notice_id=72", "2027년 상반기 초고성능컴퓨터 활용 수요조사 안내"),
                                                         ("/notices/?notice_id=80", "슈퍼컴퓨터 전문가 양성 교육 안내")])
        for _, src, _, srcset in slides:
            self.assertTrue(src.startswith("/media/uploads/2026/10/") and src.endswith("-1024x576.webp"), src)
            # 원본(1672px)은 넣지 않는다. WebP는 1536px까지(2026-11-29)
            self.assertEqual([part.rsplit(" ", 1)[1] for part in srcset.split(", ")], ["1024w", "300w", "768w", "1536w"])
            for part in srcset.split(", "):
                self.assertEqual(self.client.get(part.rsplit(" ", 1)[0]).status_code, 200, part)
        data = json.loads(re.search(r'<script type="application/json" class="hpcc-events">(.*?)</script>', page, re.S).group(1))
        old = seed.load("home.json")["events"]
        self.assertEqual(data["events"], old)  # 제목·기간·설명(줄바꿈 글자까지)이 M1의 고정 자료와 같다
        self.assertIn('data-slide-count aria-label="전체 3개 중 1번째 이미지">1/3</span>', page)

    def test_heavy_formats_stop_at_1024_in_srcset(self):
        # 운영의 알림판은 워드프레스에서 옮긴 PNG(1536px 1.2–1.3MB, 원본 1.7–1.8MB) — srcset에는 1024px까지만
        from content.views import banner_slides

        target = notice(title="가상 공지 PNG")
        variants = [{"file": f"uploads/2026/10/x-{w}.png", "w": w, "h": w * 9 // 16} for w in (1024, 300, 768, 1536, 1672)]
        Banner.objects.create(title="PNG 알림판", image="uploads/2026/10/x.png", width=1672, height=940, variants=variants, notice=target)
        slide = banner_slides()[0]
        self.assertEqual([part.rsplit(" ", 1)[1] for part in slide["srcset"].split(", ")], ["1024w", "300w", "768w"])
        self.assertTrue(slide["src"].endswith("x-1024.png"))

    def test_banner_webp_command_previews_then_swaps_only_matching_twins(self):
        from io import StringIO
        from pathlib import Path

        from django.core.management import call_command

        def png(w, h):
            return PNG[:16] + struct.pack(">II", w, h) + bytes(600)

        def webp(w, h):
            return b"RIFF" + bytes(4) + b"WEBPVP8X" + bytes(8) + (w - 1).to_bytes(3, "little") + (h - 1).to_bytes(3, "little") + bytes(20)

        folder = Path(self.media) / "uploads/2026/10"
        folder.mkdir(parents=True)
        sizes = {"": (1672, 940), "-1024x576": (1024, 576), "-300x169": (300, 169)}
        for suffix, (w, h) in sizes.items():
            (folder / f"a{suffix}.png").write_bytes(png(w, h))
            (folder / f"a{suffix}.webp").write_bytes(webp(w, h))
            (folder / f"b{suffix}.png").write_bytes(png(w, h))
        (folder / "b.webp").write_bytes(webp(1672, 940))   # b는 사본 WebP가 없다 → 건드리지 않는다
        variants = lambda key: [{"file": f"uploads/2026/10/{key}{s}.png", "w": w, "h": h} for s, (w, h) in sizes.items() if s]
        a = Banner.objects.create(title="a", image="uploads/2026/10/a.png", width=1672, height=940, variants=variants("a"), notice=notice(title="가"))
        b = Banner.objects.create(title="b", image="uploads/2026/10/b.png", width=1672, height=940, variants=variants("b"), notice=notice(title="나"))
        out = StringIO()
        call_command("hpc_banner_webp", stdout=out)
        self.assertIn("미리 보기: 알림판 1개", out.getvalue())
        self.assertIn(f"알림판 {b.pk}: 건너뜀 — WebP 없음", out.getvalue())
        a.refresh_from_db()
        self.assertEqual(a.image.name, "uploads/2026/10/a.png")   # 미리 보기는 바꾸지 않는다
        call_command("hpc_banner_webp", "--apply", stdout=StringIO())
        a.refresh_from_db()
        b.refresh_from_db()
        self.assertEqual(a.image.name, "uploads/2026/10/a.webp")
        self.assertEqual([v["file"] for v in a.variants], ["uploads/2026/10/a-1024x576.webp", "uploads/2026/10/a-300x169.webp"])
        self.assertEqual(b.image.name, "uploads/2026/10/b.png")
        self.assertTrue((folder / "a.png").exists())   # 원래 파일은 지우지 않는다

    def test_home_reads_models(self):
        page = self.client.get("/").content.decode()
        self.assertIn('<li class="hpcc-empty">등록된 공지사항이 없습니다.</li>', page)
        self.assertIn(">1/1</span>", page)
        for i in range(7):
            notice(title=f"가상 공지 {i}", days_ago=i)
        notice(title="가상 초안", status=DRAFT)
        Event.objects.create(title="나 일정", body="<p>설명 <b>굵게</b></p>", start=date(2026, 12, 1), end=date(2026, 12, 3))
        Event.objects.create(title="가 일정", body="", start=date(2026, 12, 5), end=date(2026, 12, 5))
        Event.objects.create(title="초안 일정", start=date(2026, 12, 5), end=date(2026, 12, 5), status=DRAFT)
        bad = Event.objects.create(title="날짜가 틀린 일정", start=date(2026, 12, 5), end=date(2026, 12, 5))
        Event.objects.filter(pk=bad.pk).update(end=date(2026, 12, 1))
        page = self.client.get("/").content.decode()
        self.assertEqual(re.findall(r"<span>(가상 공지 \d)</span>", page), [f"가상 공지 {i}" for i in range(5)])  # 최신 5개
        self.assertNotIn("가상 초안", page)
        data = json.loads(re.search(r'class="hpcc-events">(.*?)</script>', page, re.S).group(1))
        self.assertEqual(data["events"], [{"title": "가 일정", "start": "2026-12-05", "end": "2026-12-05", "description": ""},
                                          {"title": "나 일정", "start": "2026-12-01", "end": "2026-12-03", "description": "설명 굵게"}])
        self.assertEqual(data["today"], timezone.localdate().isoformat())
        first = Event.objects.get(title="나 일정")
        chosen = json.loads(re.search(r'class="hpcc-events">(.*?)</script>', self.client.get(f"/?center_event={first.pk}").content.decode(), re.S).group(1))
        self.assertEqual(chosen["selected"], "2026-12-01")
        self.assertEqual(json.loads(re.search(r'class="hpcc-events">(.*?)</script>', self.client.get(f"/?center_event={bad.pk}").content.decode(), re.S).group(1))["selected"], "")

    def test_banners_follow_order_and_skip_unusable_ones(self):
        a, b, hidden = notice(title="공지 가"), notice(title="공지 나"), notice(title="초안 공지", status=DRAFT)

        def banner(title, target, order, image="uploads/x.png", status=PUBLISH):
            return Banner.objects.create(title=title, notice=target, order=order, image=image, width=10, height=5, status=status)

        banner("둘째", a, 2)
        banner("첫째", b, 1)
        banner("", a, 3)  # 제목이 없으면 공지 제목이 대체 글
        banner("공지가 초안", hidden, 0)
        banner("그림 없음", a, 0, image="")
        banner("초안 알림판", a, 0, status=DRAFT)
        Banner.objects.create(title="공지 없음", order=0, image="uploads/x.png")
        page = self.client.get("/").content.decode()
        self.assertEqual(re.findall(r'<a class="hpcc-slide" hidden href="[^"]+"><img [^>]*alt="([^"]*)"', page), ["첫째", "둘째", "공지 가"])
        self.assertIn(">1/4</span>", page)


# ── FAQ ─────────────────────────────────────────────────────────────────

class FaqTests(TestCase):
    def faq(self, title, group="", note="", order=0, body="<p>가상 답</p>", status=PUBLISH):
        """group: 옛 분류 값(""·g1–g5) — 마이그레이션 0005가 만든 분류 표의 key로 찾는다."""
        return Faq.objects.create(title=title, category=FaqCategory.objects.get(key="wp:" + group), note=note, order=order, body=body, status=status)

    def keys(self):
        return {f"c{c.pk}": c.key.removeprefix("wp:") for c in FaqCategory.objects.all()}

    def test_groups_order_counts_and_badges(self):
        a = self.faq("셋째", "g1", "FAQ 12 · 운영 정책 확인 필요", order=5)
        b = self.faq("첫째", "g1", "", order=1)
        c = self.faq("홈 질문", "", "", order=9, body="줄 하나\n\n줄 둘")
        d = self.faq("센터 질문", "g5", "2025년 자료")  # 옛 배지는 0005가 화면 글자 그대로 바꿨다
        self.faq("초안 질문", "g2", status=DRAFT)
        page = self.client.get("/faq/").content.decode()
        self.assertEqual(re.findall(r'<details class="hfaq-item" id="faq-(\d+)">', page), [str(x.pk) for x in (c, b, a, d)])
        keys = self.keys()
        buttons = re.findall(r'<button type="button" data-group="([^"]*)" aria-pressed="(?:true|false)">([^<]*)<span>(\d+)</span>', page)
        self.assertEqual([(keys.get(k, k), label, n) for k, label, n in buttons],
                         [("all", "전체 ", "4"), ("", "홈페이지 이용 ", "1"), ("g1", "접속·인증 ", "2"), ("g5", "센터 소개 ", "1")])
        self.assertNotIn("<span>0</span>", page)  # 최종 점검 C7: 글이 없는 분류(초안만 있는 g2 포함)는 단추도 내지 않는다
        self.assertEqual([keys[k] for k in re.findall(r'<section class="hfaq-group" data-group="([^"]*)"', page)], ["", "g1", "g5"])  # 글이 없는 분류는 숨김
        self.assertIn('<p id="hfaq-count" role="status" aria-live="polite">전체 4개 질문</p>', page)
        self.assertNotIn("초안 질문", page)
        self.assertIn(f'<summary><span class="hfaq-badge">운영 정책 확인 필요</span><span class="hfaq-question">셋째</span></summary>', page)
        self.assertIn('<span class="hfaq-badge">2025년 자료</span><span class="hfaq-question">센터 질문</span>', page)
        self.assertIn(f'<summary><span class="hfaq-question">첫째</span></summary>', page)
        self.assertIn("<p>줄 하나</p>\n<p>줄 둘</p>", page)
        self.assertEqual(page.count('<p class="hfaq-answer-link"><a href="/qna/">이 내용으로 Q&amp;A 문의하기 →</a></p>'), 1)  # 「확인 필요」 배지에만
        self.assertEqual(page.count('<p class="hfaq-source">'), 1)
        self.assertIn(f'<details class="hfaq-item" id="faq-{a.pk}">', page)  # #faq-N 주소로 바로 여는 기능은 남는다
        self.assertNotIn("hfaq-permalink", page)  # 2026-11-26 UI 다듬기 2번: 「이 질문 링크」·예시 검색어 삭제
        self.assertIn('placeholder="검색어 입력"', page)
        self.assertNotIn('placeholder="예: 신청, VPN', page)  # FAQ 검색창만(메뉴 검색 창의 예시는 범위 밖)
        for asset in ("content/faq.css", "content/faq.js", "theme/page-blocks.css"):
            self.assertIn(asset, page)

    def test_category_admin_add_rename_order_and_protected_delete(self):
        """2026-11-26 사이트 보완 2번: 분류는 관리 화면에서 더하고 고치고 지운다. 글이 있는 분류는 지우지 못한다."""
        from applications.tests.base import role_member

        client = self.client
        client.force_login(role_member("faqcat@example.org", "내용 담당"))
        r = client.post("/manage/content/faqcategory/add/", {"name": "새 가상 분류", "order": "5", "intro": "", "link_url": "", "link_label": ""})
        self.assertEqual(r.status_code, 302)
        new = FaqCategory.objects.get(name="새 가상 분류")
        item = Faq.objects.create(title="새 분류 질문", category=new, body="<p>답</p>")
        page = self.client.get("/faq/").content.decode()
        self.assertEqual(re.findall(r'<section class="hfaq-group" data-group="([^"]*)"', page)[0], f"c{new.pk}")  # 순서 5 → 맨 앞
        client.post(f"/manage/content/faqcategory/{new.pk}/change/", {"name": "이름 바꾼 분류", "order": "99", "intro": "한 줄 안내",
                                                                       "link_url": "", "link_label": ""})
        page = self.client.get("/faq/").content.decode()
        self.assertIn(f'<section class="hfaq-group" data-group="c{new.pk}" aria-label="이름 바꾼 분류">', page)
        self.assertIn('<p class="hfaq-source">한 줄 안내 </p>', page)
        # 글이 있으면 지우지 못한다(Django가 막고 그 글을 보여 준다)
        r = client.post(f"/manage/content/faqcategory/{new.pk}/delete/", {"post": "yes"})
        self.assertTrue(FaqCategory.objects.filter(pk=new.pk).exists())
        self.assertContains(r, "새 분류 질문")
        # 글을 다른 분류로 옮기면 지워진다
        item.category = FaqCategory.objects.get(key="wp:")
        item.save()
        self.assertEqual(client.post(f"/manage/content/faqcategory/{new.pk}/delete/", {"post": "yes"}).status_code, 302)
        self.assertFalse(FaqCategory.objects.filter(pk=new.pk).exists())
        # 심사 담당은 분류 화면을 쓰지 못한다
        client.force_login(role_member("faqcat-r@example.org", "심사 담당"))
        self.assertEqual(client.get("/manage/content/faqcategory/").status_code, 403)

    def test_old_single_address_is_just_home(self):
        """옛 FAQ 단독 주소(/?hkc_faq=…, /?post_type=hkc_faq&p=N)의 이동은 2026-11-29에 지웠다: 그냥 홈이다."""
        item = self.faq("신청은 어떤 순서로 진행하나요?", body="<p>가상 답 하나</p>")
        for url in (f"/?post_type=hkc_faq&p={item.pk}", "/?hkc_faq=신청은-어떤-순서로-진행하나요"):
            self.assertEqual(self.client.get(url).status_code, 200, url)


# ── 사이트 검색(지움) ───────────────────────────────────────────────────

class SearchRemovedTests(TestCase):
    """글 내용 점검 23번(2026-11-25): 사이트 검색 화면을 지웠다. 옛 주소 /?s=낱말 의 301 이동도 2026-11-29에 지웠다(그냥 홈), 둘째 쪽부터의 주소는 없는 주소다."""

    def test_old_search_address_is_just_home(self):
        for url in ("/?s=", "/?s=신청", "/?s=<script>alert(1)</script>"):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200, url)
            self.assertNotIn("<script>alert(1)</script>", response.content.decode(), url)

    def test_paged_search_address_is_gone(self):
        for url in ("/page/2/?s=신청", "/page/2/"):
            self.assertEqual(self.client.get(url).status_code, 404, url)


class LinkTests(TestCase):
    def test_menu_links_reach_real_screens(self):
        home = self.client.get("/").content.decode()
        footer = home[home.index('<footer id="footer"'):]
        self.assertIn('<a href="#header">맨 위로</a>', footer)  # 바닥 링크는 「맨 위로」만(글 내용 점검 1번)
        self.assertNotIn("온라인 문의", footer)
        for url in ("/notices/", "/faq/", "/qna/"):
            self.assertIn(f'href="{url}"', home)
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200, url)
            self.assertNotIn("error404", response.content.decode())
        self.assertEqual(texts.text("t5b62b21c4e5f0ac0c2d2"), "일정 관리 →")
