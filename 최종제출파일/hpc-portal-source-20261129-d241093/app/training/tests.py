"""M7: 사용 교육·사용 모의(이메일 확인 회원 전용 — 운영 D044, P010·P011). 접근 차단 전수, 본문이 운영 반영본과 같은지, 사용 모의의 자산 순서·설정값, 동기화 기록."""
import hashlib
import json
import re
from pathlib import Path

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase, override_settings

from accounts import keys, roles
from core import menus, pages

from . import access, views

BASE = Path(__file__).resolve().parent
URLS = {"home": "/usage-training/", "ch1": "/usage-training/supercomputer/", "ch2": "/usage-training/linux-cli/",
        "ch3": "/usage-training/pbs-alps/", "ch4": "/usage-training/python-r/", "sim": "/usage-simulation/"}
FORBIDDEN = re.compile("moba" + "xterm|mo" + "batek|Mo" + "ba", re.I)
RUNTIME = "/opt/hpc-runtime-pack/v1"  # 로컬 Docker에서만 있는 런타임 묶음(없으면 그 시험은 건너뛴다)


def user(email, group=None, verified=True, **flags):
    """verified=True면 이메일 확인을 마친 회원(가입을 끝낸 보통 회원)."""
    account = get_user_model().objects.create_user(username=email.split("@")[0], email=email, password="x", **flags)
    if verified:
        account.verified_email_key = keys.email_key(email)
        account.save()
    if group:
        account.groups.add(Group.objects.get(name=group))
    return account


def menu_urls(html):
    """화면의 모든 메뉴(위 메뉴·메뉴 검색·왼쪽 메뉴·바닥)에 있는 링크."""
    return set(re.findall(r'href="(/usage-(?:training|simulation)/[^"]*)"', html))


class AccessTests(TestCase):
    """접근 차단 전수: 보는 사람 8 × 화면 6 + 메뉴·검색. 이메일 확인을 마친 회원이면 역할과 무관하게 본다(담당자는 확인한 것으로 본다)."""

    @classmethod
    def setUpTestData(cls):
        cls.viewers = {
            "비로그인": None,
            "회원": user("member@example.org"),
            "이메일 확인 전 회원": user("unverified@example.org", verified=False),
            "심사 담당 그룹만(is_staff 아님)": user("group-only@example.org", group=roles.REVIEWER),
            "닫힌 담당자 계정": user("closed@example.org", is_staff=True, is_active=False),
            "담당자(그룹 없음)": user("staff@example.org", verified=False, is_staff=True),
            "내용 담당": user("content@example.org", group=roles.CONTENT, is_staff=True),
            "superuser": user("root@example.org", is_staff=True, is_superuser=True),
        }
        cls.allowed = {"회원", "심사 담당 그룹만(is_staff 아님)", "담당자(그룹 없음)", "내용 담당", "superuser"}

    def login(self, name):
        self.client.logout()
        if self.viewers[name] is not None and self.viewers[name].is_active:
            self.client.force_login(self.viewers[name])

    def test_screens(self):
        for name in self.viewers:
            self.login(name)
            for key, url in URLS.items():
                with self.subTest(viewer=name, url=url):
                    response = self.client.get(url)
                    html = response.content.decode()
                    self.assertEqual(response["Cache-Control"], "private, no-store")
                    self.assertEqual(response["X-Robots-Tag"], "noindex, nofollow")
                    if name in self.allowed:
                        self.assertEqual(response.status_code, 200)
                        self.assertIn('id="hpc-sim-root"' if key == "sim" else 'class="hpc-edu"', html)
                    else:
                        self.assertNotIn("hpc-edu", html)
                        self.assertNotIn("hpc-sim", html)
                        self.assertNotIn("static/training/", html)  # 자산 주소도 내지 않는다
                        self.assertEqual(response.status_code, 302)
                        self.assertEqual(response["Location"], "/join/" if name == "이메일 확인 전 회원" else
                                         "/my-page/?redirect_to=http%3A%2F%2Ftestserver" + url.replace("/", "%2F"))

    def test_menus(self):  # 사이트 검색은 글 내용 점검 23번(2026-11-25)에서 지웠다
        restricted = {p["url"] for p in access.restricted_pages()}
        self.assertEqual(restricted, set(URLS.values()))
        for name, viewer in self.viewers.items():
            self.login(name)
            with self.subTest(viewer=name):
                home = self.client.get("/").content.decode()
                not_found = self.client.get("/no-such-page/").content.decode()  # 왼쪽 메뉴에 위 메뉴 전체가 나오는 화면
                # 2026-11-26 사이트 보완 7번: 두 링크는 누구에게나 보인다. 장 목록은 그 묶음을 볼 때만(볼 수 없는 사람은 거기에 갈 수 없다).
                self.assertEqual(menu_urls(home), {"/usage-training/", "/usage-simulation/"})
                self.assertEqual(menu_urls(not_found), {"/usage-training/", "/usage-simulation/"})
                if name not in self.allowed:
                    self.assertEqual(self.client.get("/usage-training/").status_code, 302)  # 누르면 로그인·가입 화면으로

    def test_post_is_rejected(self):
        self.login("superuser")
        for url in URLS.values():
            self.assertEqual(self.client.post(url).status_code, 405)

    def test_can_view_is_verified_member_rule(self):
        self.assertEqual({name for name, viewer in self.viewers.items() if access.can_view(viewer)}, self.allowed)


class EduTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.staff = user("member@example.org")  # 일반 회원(담당자가 아니어도 본다)

    def setUp(self):
        self.client.force_login(self.staff)

    def test_files_match_live_manifest(self):
        """본문 파일 5개가 운영 반영 때의 목록(edu-v2-20261124/pages/manifest.json)의 sha256과 같다."""
        listed = json.loads((BASE / "pages" / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(listed), ["ch1", "ch2", "ch3", "ch4", "home"])
        for key, entry in listed.items():
            data = (BASE / "pages" / entry["file"]).read_bytes()
            self.assertEqual((hashlib.sha256(data).hexdigest(), len(data)), (entry["sha256"], entry["bytes"]), key)
            self.assertEqual((URLS[key], pages.by_path(URLS[key])["title"]), (entry["url"], entry["title"]))

    def test_rendered_markup_is_the_file(self):
        """화면의 (왼쪽 메뉴 아래 조각 + 본문)을 다시 합치면 본문 파일(블록 표시만 뗀 것)과 글자까지 같다."""
        for key in ("home", "ch1", "ch2", "ch3", "ch4"):
            with self.subTest(page=key):
                source = (BASE / "pages" / f"{key}.html").read_text(encoding="utf-8")
                source = source.replace("<!-- wp:html -->\n", "").replace("<!-- /wp:html -->", "")
                html = self.client.get(URLS[key]).content.decode()
                body = re.search(r'<div class="conBody page-body">(.*)</div></div></main>', html, re.S).group(1)
                side = re.search(r"</ul></nav>(.*?)</aside>", html, re.S).group(1)
                if key == "home":
                    self.assertEqual(side, "")
                    self.assertEqual(body, source)
                    continue
                self.assertIn('<div class="hpc-edu-side">', side)
                self.assertNotIn("hpc-edu-side", body)
                marker = re.search(r"<!--hpc-edu-side-->(.*?)<!--/hpc-edu-side-->(\s*)", source, re.S)
                self.assertEqual(side, marker.group(1).strip())
                self.assertEqual(body, source[:marker.start()] + source[marker.end():])
                self.assertEqual(hashlib.sha256((body[:marker.start()] + marker.group(0) + body[marker.start():]).encode()).hexdigest(),
                                 hashlib.sha256(source.encode()).hexdigest())

    def test_frame(self):
        html = self.client.get(URLS["ch2"]).content.decode()
        self.assertIn("<title>2장. 리눅스 CLI와 HPC 환경 - 슈퍼컴퓨팅센터</title>", html)
        self.assertIn('<div class="page-heading"><h1 id="title">2장. 리눅스 CLI와 HPC 환경</h1></div>', html)
        self.assertIn('<body class="page-template-default page page-id-373 page-child parent-pageid-11 hpc-portal', html)
        # 0.8.4: 경로에 메뉴의 상위 페이지 링크. 0.8.5: 왼쪽 메뉴의 「사용 교육」 아래에 장 목록, 지금 장에 표시
        self.assertIn('<span>사용 안내</span><span aria-hidden="true">›</span><a href="/usage-training/">사용 교육</a>'
                      '<span aria-hidden="true">›</span><strong>2장. 리눅스 CLI와 HPC 환경</strong>', html)
        self.assertIn('<li class="on"><a href="/usage-training/">사용 교육<span aria-hidden="true">›</span></a><ul class="depth02">'
                      '<li><a href="/usage-training/supercomputer/">1장. 슈퍼컴퓨터의 이해와 구조</a></li>'
                      '<li class="on"><a href="/usage-training/linux-cli/" aria-current="page">2장. 리눅스 CLI와 HPC 환경</a></li>'
                      '<li><a href="/usage-training/pbs-alps/">3장. PBS 및 ALPS 작업 실행</a></li>'
                      '<li><a href="/usage-training/python-r/">4장. Python·R로 Iris 데이터 다루기</a></li></ul></li>', html)
        version = views.manifest()["version"]
        self.assertIn(f'href="/static/training/edu/edu.css?ver={version}"', html)
        self.assertIn(f'src="/static/training/edu/edu.js?ver={version}"', html)
        # 위 메뉴와 메뉴 검색에는 장 목록이 없다
        self.assertEqual(html.count("/usage-training/linux-cli/"), 1)
        home = self.client.get(URLS["home"]).content.decode()
        self.assertIn('<li class="on"><a href="/usage-training/" aria-current="page">사용 교육', home)
        self.assertIn('<body class="page-template-default page page-id-11 page-parent hpc-portal', home)
        self.assertIn('<ul class="depth02"><li><a href="/usage-training/supercomputer/">', home)

    def test_child_pages_not_expanded_elsewhere(self):
        for url in ("/", "/usage-simulation/", "/application-training/"):
            self.assertNotIn("depth02", self.client.get(url).content.decode(), url)
        # 센터 소개는 하위 페이지 대신 본문 목차(menus.json anchors)만 펼친다(글 내용 점검 3번).
        center = self.client.get("/center/").content.decode()
        self.assertEqual(re.findall(r'<ul class="depth02">.*?</ul>', center), [
            '<ul class="depth02"><li><a href="#center-overview">센터 개요</a></li><li><a href="#center-history">센터 연혁</a></li>'
            '<li><a href="#center-equipment">주요 장비</a></li></ul>'])

    def test_no_forbidden_names(self):
        for file in (BASE / "pages").glob("*.html"):
            self.assertIsNone(FORBIDDEN.search(file.read_text(encoding="utf-8")), file.name)


class SimulationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.staff = user("member@example.org")  # 일반 회원

    def setUp(self):
        self.client.force_login(self.staff)

    def page(self):
        html = self.client.get(URLS["sim"]).content.decode()
        return html, json.loads(re.search(r'<script type="application/json" id="hpc-training-config">(.*?)</script>', html, re.S).group(1))

    def test_assets_in_plugin_order(self):
        """스타일 3개·스크립트 17개가 hpc-training.php의 등록 순서(의존 먼저)대로, 판 번호를 붙여 나온다."""
        html, _ = self.page()
        info = views.manifest()
        scripts = re.findall(r'<script src="/static/training/([^"?]+)\?ver=([^"]+)"></script>', html)
        self.assertEqual(scripts, [(s["path"], s["ver"]) for s in info["scripts"]])
        styles = re.findall(r'<link rel="stylesheet" href="/static/training/([^"?]+)\?ver=([^"]+)" media="all">', html)
        self.assertEqual(styles, [(s["path"], s["ver"]) for s in info["styles"]])
        order = [path for path, _ in scripts]
        self.assertEqual(order[-1], "ui/simulator.js")
        for first, later in (("engine/events.js", "engine/cli-engine.js"), ("runtime/live-run.js", "engine/cli-engine.js"),
                             ("vendor/xterm.js", "vendor/addon-fit.js"), ("vendor/addon-fit.js", "ui/terminal-view.js"),
                             ("engine/cli-engine.js", "ui/terminal-view.js"), ("ui/session-dialog.js", "ui/sftp-panel.js"),
                             ("ui/sftp-panel.js", "ui/app-shell.js"), ("ui/desk-view.js", "ui/simulator.js")):
            self.assertLess(order.index(first), order.index(later), (first, later))
        self.assertEqual({v for p, v in scripts if p.startswith("vendor/")}, {"0.2.0"})
        self.assertEqual({v for p, v in scripts if not p.startswith("vendor/")}, {info["version"]})
        for path, _ in scripts + styles:  # 가져온 자산이 실제로 있다
            self.assertTrue((BASE / "static" / "training" / path).is_file(), path)
        self.assertLess(html.index("/static/training/sim-shell.css"), html.index('id="hpc-portal-css"'))  # 테마 스타일보다 앞

    def test_markup(self):
        html, _ = self.page()
        body = re.search(r'<div class="conBody page-body">(.*)</div></div></main>', html, re.S).group(1)
        self.assertTrue(body.startswith('<div class="notice-box" role="note">모바일 버전에서는 지원하지 않으며, 전체화면 사용을 추천합니다.</div>'
                                        '<p class="lead">로그인 노드에 접속한 터미널에서 사용 교육 2·3·4장의 명령을 직접 해 봅니다. '
                                        '코스 A는 장별 명령 연습, 코스 B는 처음부터 끝까지 이어지는 실전 시나리오입니다.</p>\n'
                                        '<div id="hpc-sim-root" class="hpc-sim-root"><div id="hpc-sim-app"></div><div class="hpc-sim-fallback"><h2>연습 안내</h2>'))
        self.assertTrue(body.endswith('</script>\n<p><a class="button secondary" href="/usage-training/">사용 교육으로 돌아가기 →</a></p>\n'))
        self.assertIn(views.manifest()["sim_inner_html"], body)
        self.assertIn("<noscript><p>JavaScript가 꺼져 있어", body)
        self.assertNotIn("data-test-hooks", html)
        self.assertNotIn("wp:", body)
        self.assertNotIn("[hpc_terminal_sim]", body)

    @override_settings(HPC_TRAINING_TEST_HOOKS=True)
    def test_test_hooks_only_when_set(self):
        self.assertIn('<div id="hpc-sim-root" class="hpc-sim-root" data-test-hooks="true">', self.page()[0])

    @override_settings(HPC_TRAINING_LIVE=False)
    def test_config_live_off(self):
        _, config = self.page()
        self.assertEqual(list(config), ["explain", "bash", "trainingUrl", "live", "progress_key"])  # render.php와 같은 키·순서 + 진도 저장 키
        self.assertRegex(config["progress_key"], r"^[0-9a-f]{16}$")  # 계정마다 다른 값(계정 번호는 드러나지 않는다)
        self.assertIsNone(config["live"])
        self.assertEqual(config["bash"], {"bundle": "http://testserver/static/training/vendor/just-bash.js?ver=" + views.manifest()["justbash_version"]})
        self.assertEqual(config["trainingUrl"], "http://testserver/usage-training/")
        self.assertEqual(config["explain"]["scripts"], {})
        self.assertEqual(config["explain"]["commands"], json.loads((BASE / "data/plugin/explain/commands.json").read_text(encoding="utf-8")))

    def test_config_live_needs_manifest(self):
        """실제 실행: 스위치가 켜져 있어도 묶음 설명서를 서버에서 읽지 못하면 꺼진 것으로 본다. 주소는 같은 사이트 경로만."""
        with override_settings(HPC_TRAINING_LIVE=True, HPC_RUNTIME_DIR="/no/such/folder"):
            self.assertIsNone(self.page()[1]["live"])
        with override_settings(HPC_TRAINING_LIVE=True, HPC_RUNTIME_DIR=""):
            self.assertIsNone(self.page()[1]["live"])
        for bad in ("https://example.org/hpc-runtime/v1/", "//example.org/x/", "/a/../b/", "hpc-runtime/", "/a b/", ""):
            with override_settings(HPC_RUNTIME_URL=bad):
                self.assertEqual(views.runtime_url(), "", bad)
        with override_settings(HPC_RUNTIME_URL="/hpc-runtime/v1"):
            self.assertEqual(views.runtime_url(), "/hpc-runtime/v1/")

    def test_runtime_manifest_rules(self):
        import tempfile

        good = {"schema": "hpc-training-runtime/1", "notice": "NOTICE.txt",
                "python": {"runtime": "pyodide 1", "python": "3.14.2", "bytes": 10, "first_bytes": 7},
                "r": {"runtime": "webr 1", "r": "4.6.0", "bytes": 20}, "syntax": {"runtime": "ts 1", "c": "c 1", "bytes": 3}}
        with tempfile.TemporaryDirectory() as folder:
            def write(data, notice=True):
                Path(folder, "manifest.json").write_text(json.dumps(data), encoding="utf-8")
                if notice:
                    Path(folder, "NOTICE.txt").write_text("x", encoding="utf-8")
                elif Path(folder, "NOTICE.txt").exists():
                    Path(folder, "NOTICE.txt").unlink()
                return views.read_runtime_manifest(folder)

            self.assertEqual(write(good), {"notice": "NOTICE.txt", "python": {"bytes": 10, "runtime": "pyodide 1", "version": "3.14.2", "first_bytes": 7},
                                           "r": {"bytes": 20, "runtime": "webr 1", "version": "4.6.0"},
                                           "syntax": {"bytes": 3, "runtime": "ts 1", "version": "c 1"}})
            self.assertIsNone(write(good, notice=False))
            self.assertIsNone(write({**good, "schema": "other"}))
            self.assertIsNone(write({**good, "notice": "../x.txt"}))
            self.assertIsNone(write({k: v for k, v in good.items() if k != "r"}))
            Path(folder, "manifest.json").write_text("{", encoding="utf-8")
            self.assertIsNone(views.read_runtime_manifest(folder))
            with override_settings(HPC_TRAINING_LIVE=True, HPC_RUNTIME_DIR=folder, HPC_RUNTIME_URL="/hpc-runtime/v1/"):
                write(good)
                live = self.page()[1]["live"]
                self.assertEqual(list(live), ["base", "python", "r", "notice", "image", "worker"])  # live.php와 같은 키·순서
                self.assertEqual((live["base"], live["notice"], live["worker"]),
                                 ("http://testserver/hpc-runtime/v1/", "http://testserver/hpc-runtime/v1/NOTICE.txt", "http://testserver/static/training/runtime/"))
                self.assertEqual(live["python"], {"bytes": 10, "runtime": "pyodide 1", "version": "3.14.2", "first_bytes": 7})
                self.assertEqual(live["image"], {"python": {"packages": ["pandas", "scikit-learn", "matplotlib"]}, "r": {"packages": ["MASS", "dplyr", "ggplot2"]}})

    def test_local_runtime_pack_when_mounted(self):
        if not Path(RUNTIME, "manifest.json").is_file():
            self.skipTest("런타임 묶음이 연결돼 있지 않다")
        info = views.read_runtime_manifest(RUNTIME)
        self.assertEqual((info["notice"], info["python"]["version"], info["r"]["version"]), ("NOTICE.txt", "3.14.2", "4.6.0"))

    def test_json_script_is_safe(self):
        text = views.json_script({"a": "</script><!-- {{x}} & 'q'", "b": "한글 "})
        self.assertNotIn("<", text)
        self.assertNotIn("&", text)
        self.assertNotIn("'", text)
        self.assertEqual(json.loads(text), {"a": "</script><!-- {{x}} & 'q'", "b": "한글 "})

    def test_data_folder_is_not_served(self):
        for url in ("/static/training/data/manifest.json", "/static/data/plugin/training-facts.json", "/training/data/manifest.json"):
            self.assertEqual(self.client.get(url).status_code, 404, url)


class RuntimeFileTests(TestCase):
    """로컬 개발 전용 런타임 파일 내주기(운영은 웹 서버가 한다)."""

    def test_only_in_debug(self):
        import tempfile

        from django.http import Http404
        from django.test import RequestFactory

        request = RequestFactory().get("/hpc-runtime/v1/a.wasm")
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "a.wasm").write_bytes(b"\0asm")
            Path(folder, ".htaccess").write_text("x", encoding="utf-8")
            with override_settings(DEBUG=False, HPC_RUNTIME_DIR=folder):
                with self.assertRaises(Http404):
                    views.runtime_file(request, "a.wasm")
            with override_settings(DEBUG=True, HPC_RUNTIME_DIR=folder):
                response = views.runtime_file(request, "a.wasm")
                self.assertEqual((response.status_code, response["Content-Type"]), (200, "application/wasm"))
                response.close()
                for bad in ("../a.wasm", ".htaccess", "none.js", "/etc/passwd"):
                    with self.assertRaises(Http404):
                        views.runtime_file(request, bad)


class SyncTests(TestCase):
    """tools/sync_training.py가 가져온 것의 기록."""

    def test_manifest_hashes_match_files(self):
        info = views.manifest()
        roots = {"static": BASE / "static" / "training", "data": BASE / "data" / "plugin", "pages": BASE / "pages"}
        for group, files in info["files"].items():
            on_disk = {p.relative_to(roots[group]).as_posix() for p in roots[group].rglob("*") if p.is_file()}
            self.assertEqual(on_disk, set(files), group)
            for rel, digest in files.items():
                self.assertEqual(hashlib.sha256((roots[group] / rel).read_bytes()).hexdigest(), digest, rel)
        self.assertRegex(info["version"], r"^\d+\.\d+\.\d+$")

    def test_ported_php_is_current(self):
        """Django가 옮긴 PHP(접근 검사·설정값 조립·실제 실행 설정)가 가져온 판과 같은 것이다.
        실패하면: 바뀐 PHP를 읽어 training/views.py·access.py·템플릿을 맞춘 뒤 `python tools/sync_training.py --mark-ported`."""
        info, ported = views.manifest(), json.loads((BASE / "data" / "ported.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(ported["php"]), ["includes/access.php", "includes/edu.php", "includes/live.php", "includes/render.php"])
        for rel, digest in ported["php"].items():
            self.assertEqual(info["php"][rel], digest, rel)
        # 판 번호는 견주지 않는다: 그 PHP가 그대로면 판이 올라도 도구만 다시 돌리면 된다(hpc-training.php의 등록 줄은 도구가 뽑는다).

    def test_no_forbidden_names_on_screen_assets(self):
        hits = [p.name for p in (BASE / "static" / "training").rglob("*") if p.suffix in (".js", ".css") and "vendor" not in p.parts
                and FORBIDDEN.search(p.read_text(encoding="utf-8"))]
        self.assertEqual(hits, [])


class MenuContextTests(TestCase):
    def test_parent_rule_only_for_pages_without_own_item(self):
        from django.test import RequestFactory

        staff = user("member@example.org")
        request = RequestFactory().get("/usage-training/pbs-alps/")
        request.user = staff
        context = menus.menus_for(request)["context"]
        self.assertEqual((context["title"], context["parent"]["url"]), ("사용 안내", "/usage-training/"))
        request = RequestFactory().get("/usage-training/")
        request.user = staff
        self.assertIsNone(menus.menus_for(request)["context"]["parent"])
