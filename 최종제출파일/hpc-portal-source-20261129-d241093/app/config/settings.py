"""hpc-portal 설정. 값은 환경 변수(로컬은 .env)에서 읽는다. 비밀값을 이 파일에 적지 않는다."""
import os
import sys
from pathlib import Path

from django.utils.csp import CSP

from . import envfile

# 운영 호스팅: 저장소 밖 환경 파일(HPC_ENV_FILE, 없으면 app/ 바로 위의 hpc-portal.env)의 값을 환경 변수로 넣는다. 파일이 없으면 아무 일도 하지 않는다.
envfile.load()

BASE_DIR = Path(__file__).resolve().parent.parent


def env(name, default=None):
    value = os.environ.get(name, default)
    if value is None:
        raise RuntimeError(f"환경 변수 {name}이(가) 없습니다.")
    return value


SECRET_KEY = env("HPC_SECRET_KEY")
DEBUG = env("HPC_DEBUG", "0") == "1"
ALLOWED_HOSTS = [h for h in env("HPC_ALLOWED_HOSTS", "").split(",") if h]

# 기능 스위치. 이용자 포럼(P019, forum 앱): 꺼져 있으면 메뉴에 포럼 항목이 없고 /forum/… 은 없는 주소다. 운영은 2026-11-25부터 켜져 있다.
HPC_FORUM_ENABLED = env("HPC_FORUM_ENABLED", "0") == "1"

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "core",
    "accounts",
    "applications",
    "content",  # 글(M6): 공지·일정·알림판·FAQ(사이트 검색은 글 내용 점검 23번에서 지움)
    "qna",  # Q&A(M6)
    "forum",  # 이용자 포럼(P019): 최종 선정 회원 전용. HPC_FORUM_ENABLED가 꺼져 있으면 없는 주소다
    "staffmail",  # 담당자 메일함(P022): 사이트 관리자 전용. 메일함 계정(HPC_MAILBOX_USER)이 없으면 아무것도 하지 않는다
    "training",  # 사용 교육·사용 모의(M7, 이메일 확인 회원 전용 — P010·P011)
    "chat",  # AI 챗봇(M7)
]

AUTH_USER_MODEL = "accounts.User"
# 비밀번호 해시: Django 기본(PBKDF2). 워드프레스 해시 검사기(M8)는 남은 계정이 0명이 되어 뺐다(P025, 2026-11-26).
# 비밀번호 재설정 요청의 응답 시간 하한(초, P031). 계정이 있으면 요청 안에서 메일을 보내느라 응답이 늦어, 시간으로 가입 여부를
# 가늠할 수 있었다. 계정이 있든 없든 이 시간까지 기다렸다가 답한다. 시험을 돌릴 때는 기다리지 않는다(시험은 값을 직접 넣어 본다).
HPC_RESET_MIN_SECONDS = 0.0 if sys.argv[1:2] == ["test"] else float(env("HPC_RESET_MIN_SECONDS", "2"))

PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2SHA1PasswordHasher",
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.ScryptPasswordHasher",
]
AUTHENTICATION_BACKENDS = ["accounts.backends.EmailBackend"]
LOGIN_URL = "/my-page/"  # 로그인 화면은 마이페이지의 로그인 패널이다
CSRF_FAILURE_VIEW = "accounts.views.csrf_failure"  # 「화면이 만료되었습니다…」
# 로그인 세션: 「로그인 상태 유지」를 체크하면 14일, 아니면 브라우저를 닫을 때까지(accounts.views.login_view).
SESSION_COOKIE_AGE = 14 * 24 * 3600
SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = not DEBUG  # 운영(HTTPS)에서만 Secure
PASSWORD_RESET_TIMEOUT = 1800  # 비밀번호 재설정 링크 30분(가입 인증 링크와 같게. 사용자 확인 대상)
# IP 단독 로그인 잠금. 호스팅에서 앱이 방문자 IP를 제대로 받는 것을 확인한 뒤에만 켠다(D038).
HPC_IP_LOCK_ENABLED = env("HPC_IP_LOCK_ENABLED", "0") == "1"

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "core.middleware.SecurityHeadersMiddleware",
    "django.middleware.csp.ContentSecurityPolicyMiddleware",  # 내용 보안 정책(아래 SECURE_CSP*). 뷰가 이미 정한 CSP는 건드리지 않는다
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "accounts.middleware.LegacyUrlMiddleware",  # www. 주소를 www 없는 주소로
    "accounts.middleware.IpBlockMiddleware",  # 차단 IP의 쓰기 요청은 CSRF 검사보다 먼저 403
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "accounts.middleware.ManageGateMiddleware",  # /manage/는 담당자만
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],  # 관리 화면 공통 틀(admin/base_site.html, P021) — 앱 폴더보다 먼저 찾는다
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "django.template.context_processors.csp",  # {{ csp_nonce }}
                "core.context_processors.portal",
            ],
        },
    },
]

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.mysql",
        "NAME": env("HPC_DB_NAME"),
        "USER": env("HPC_DB_USER"),
        "PASSWORD": env("HPC_DB_PASSWORD"),
        "HOST": env("HPC_DB_HOST", "127.0.0.1"),
        "PORT": env("HPC_DB_PORT", "3306"),
        # 시험 DB 이름. 두 작업이 같은 컨테이너에서 동시에 시험을 돌릴 때만 따로 준다(기본은 Django의 test_<이름>).
        "TEST": {"NAME": env("HPC_TEST_DB_NAME", "") or None, "CHARSET": "utf8mb4", "COLLATION": "utf8mb4_unicode_ci"},
        # 운영 DB 서버(MariaDB 11.4, 2026-11-24 조회)는 쉬는 연결을 60초 뒤에 끊는다(wait_timeout=60). 웹 요청 안의 문서 변환(한도 90초)과
        # 예약 작업의 첨부 검사 뒤에 같은 연결로 다시 쓰므로, 이 연결에서만 한도를 늘린다.
        # 운영 DB 서버는 엄격 모드도 꺼져 있다(2026-11-25 점검 mysql.W002: 긴 값이 말없이 잘린다). 이 연결에서 켠다(로컬 DB는 원래 켜져 있다).
        "OPTIONS": {"charset": "utf8mb4",
                    "init_command": "SET SESSION wait_timeout=3600, sql_mode=CONCAT(@@sql_mode, ',STRICT_TRANS_TABLES')"},
    }
}

# 비밀번호 규칙은 지금 사이트와 같다: 15~128자, 문자 종류 검사 없음(accounts.signup에서 검사).
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 15}},
]

LANGUAGE_CODE = "ko-kr"
TIME_ZONE = "Asia/Seoul"
USE_I18N = True
LOCALE_PATHS = [BASE_DIR / "locale"]   # Django의 한국어 번역에 빠진 글자(「- Select an option -」)를 채운다
USE_TZ = True

STATIC_URL = "static/"
# 운영: HPC_STATIC_DIR을 공개 폴더 아래 static/으로 주면 웹 서버(LiteSpeed)가 Python을 거치지 않고 직접 낸다
# (collectstatic 뒤 `manage.py hpc_static_headers`가 그 폴더에 캐시 규칙 .htaccess를 쓴다 — docs/h/배치-절차.md 9절).
# 주지 않으면 app/ 바로 위 staticfiles/이고 WhiteNoise가 낸다(로컬·시험, 그리고 공개 폴더에 파일이 없을 때의 대비).
STATIC_ROOT = Path(env("HPC_STATIC_DIR", str(BASE_DIR.parent / "staticfiles")))
WHITENOISE_MAX_AGE = 3600  # WhiteNoise가 낼 때의 캐시 시간(초). 파일 이름에 해시가 없어 길게 두지 않는다
# 공개 미디어 폴더(M6): 관리 화면에서 올린 그림(알림판 그림, 본문 그림). 누구나 볼 수 있는 파일만 둔다.
# 로컬은 app/media/(저장소에는 넣지 않는다). 운영 위치는 HPC_MEDIA_DIR로 정한다(호스팅 관문 H).
MEDIA_URL = "/media/"
MEDIA_ROOT = env("HPC_MEDIA_DIR", str(BASE_DIR / "media"))
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# 보안 머리글: 운영(워드프레스 + mu-plugin hpc-security-headers.php)이 내는 값과 같게 한다.
# Permissions-Policy 등 「없을 때만 붙이는」 규칙은 core.middleware.SecurityHeadersMiddleware에 있다.
X_FRAME_OPTIONS = "SAMEORIGIN"
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"
SECURE_CROSS_ORIGIN_OPENER_POLICY = None  # 운영은 이 머리글을 내지 않는다
SECURE_HSTS_SECONDS = 31536000  # HTTPS 요청에서만 붙는다. 운영 값은 includeSubDomains·preload 없음
SECURE_HSTS_INCLUDE_SUBDOMAINS = False
SECURE_HSTS_PRELOAD = False
# 내용 보안 정책(CSP, 2026-11-25 P016). 스크립트는 같은 사이트 파일과 nonce가 붙은 것만, eval은 금지.
# WASM 컴파일('wasm-unsafe-eval')은 그것을 쓰는 두 화면에만 허용한다(2026-11-28 P031, 아래 HPC_CSP_WASM_POLICY —
# 이용신청 작성 화면의 RHWP 미리보기, 사용 모의의 Pyodide·webR. core.csp.allow_wasm(이용신청)·allow_inline_style(wasm=True, 사용 모의)이 그 화면의 응답에 붙인다).
# 스타일은 같은 사이트 파일과 nonce가 붙은 것만(2026-11-29 CSS 정리 3단계 — 템플릿·렌더러의 style 속성과 <style>을 CSS 파일로 옮겼다.
# Django 관리 화면 목록의 <style>은 nonce를 받는다). 사용 교육 본문 5개(training/pages, 해시 고정)의 style 속성과 사용 모의의 xterm이
# 넣는 <style>만 'unsafe-inline'이 있어야 해서, 그 화면에만 HPC_CSP_TRAINING_POLICY·HPC_CSP_SIM_POLICY를 붙인다(core.csp.allow_inline_style).
# 'unsafe-inline'은 nonce와 같이 적으면 브라우저가 무시하므로 두 정책에는 nonce를 넣지 않는다.
# 글 본문 정화기(content/html.py)는 style 속성을 남기지만 이 정책에서는 적용되지 않는다(운영 본문에 style 속성은 없다, 2026-11-29 백업 확인).
# HPC_CSP_MODE: report(기본, 막지 않고 브라우저가 위반만 알린다) / enforce(막는다) / off.
# 회원 화면(가입·비밀번호 찾기·재설정·로그아웃 확인·화면 만료·마이페이지)은 아래 HPC_AUTH_CSP_POLICY를 같은 모드로 받는다(accounts.views.auth_headers).
# 자체 CSS·JS 주소의 ?v= 판 글자(core/assets.py). 비우면 정적 .css·.js 내용의 해시를 쓴다
HPC_ASSET_VERSION = env("HPC_ASSET_VERSION", "")
HPC_CSP_MODE = env("HPC_CSP_MODE", "report")
if HPC_CSP_MODE not in ("report", "enforce", "off"):  # 잘못 적은 값으로 말없이 꺼지지 않게 시작을 막는다
    raise RuntimeError("환경 변수 HPC_CSP_MODE는 report, enforce, off 가운데 하나여야 합니다.")
HPC_CSP_POLICY = {
    "default-src": [CSP.SELF],
    "script-src": [CSP.SELF, CSP.NONCE],
    "style-src": [CSP.SELF, CSP.NONCE],
    "img-src": [CSP.SELF, "data:", "blob:"],
    "font-src": [CSP.SELF, "data:"],
    "connect-src": [CSP.SELF],
    "worker-src": [CSP.SELF, "blob:"],
    "frame-src": [CSP.SELF],
    "object-src": [CSP.NONE],
    "base-uri": [CSP.SELF],
    "form-action": [CSP.SELF],
    "frame-ancestors": [CSP.SELF],
}
HPC_CSP_WASM_POLICY = {**HPC_CSP_POLICY, "script-src": [CSP.SELF, CSP.NONCE, CSP.WASM_UNSAFE_EVAL]}
HPC_CSP_TRAINING_POLICY = {**HPC_CSP_POLICY, "style-src": [CSP.SELF, CSP.UNSAFE_INLINE]}   # 사용 교육 본문(style 속성)
HPC_CSP_SIM_POLICY = {**HPC_CSP_WASM_POLICY, "style-src": [CSP.SELF, CSP.UNSAFE_INLINE]}   # 사용 모의(WASM + xterm의 <style>)
# 회원 화면 전용(2026-11-26 P026 보강): 비밀번호·인증 링크를 다루는 화면은 사이트 틀의 같은 사이트 CSS·JS와 nonce 붙은 인라인 하나만
# 허용하고 나머지는 모두 막는다 — 서버 통신·작업자·frame·WASM 없음, 다른 사이트 안에 넣기 금지. 예전 가입 화면 단독 정책(default-src 'none')에
# 사이트 스크립트 3개(마이페이지는 회원일 때 accounts/portal-inline.js 하나 더)만 더한 것(모두 fetch·Worker·eval을 쓰지 않는다).
# 그런 화면에 서버 통신 기능을 넣으면 connect-src를 열어야 한다.
HPC_AUTH_CSP_POLICY = {
    "default-src": [CSP.NONE],
    "script-src": [CSP.SELF, CSP.NONCE],
    "style-src": [CSP.SELF],
    "img-src": [CSP.SELF, "data:"],
    "font-src": [CSP.SELF, "data:"],
    "connect-src": [CSP.NONE],
    "object-src": [CSP.NONE],
    "base-uri": [CSP.NONE],
    "form-action": [CSP.SELF],
    "frame-ancestors": [CSP.NONE],
}
SECURE_CSP = HPC_CSP_POLICY if HPC_CSP_MODE == "enforce" else {}
SECURE_CSP_REPORT_ONLY = HPC_CSP_POLICY if HPC_CSP_MODE == "report" else {}

# 기록(2026-11-27 최종 점검 B1): Django 기본 설정은 DEBUG가 꺼져 있으면 요청 오류(500의 Traceback)를 메일(ADMINS, 비어 있음)로만 보내
# 아무 데도 남지 않는다. DEBUG가 꺼져 있을 때만 django.request(ERROR 이상)·django.security를 stderr(호스팅 앱 기록)로 낸다.
# DEBUG가 켜져 있으면 Django 기본 console 처리기가 이미 내므로 두 번 찍히지 않게 걸러 둔다. 기본 형식만 쓴다(요청 본문·쿠키를 싣지 않는다).
# 앱 로거(logging.getLogger(__name__))와 Django 기본 설정은 그대로 둔다(disable_existing_loggers False, 루트는 건드리지 않는다).
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {"require_debug_false": {"()": "django.utils.log.RequireDebugFalse"}},
    "formatters": {"plain": {"format": "%(asctime)s %(levelname)s %(name)s %(message)s"}},
    "handlers": {
        "hpc_stderr": {"class": "logging.StreamHandler", "stream": "ext://sys.stderr", "level": "ERROR",
                       "filters": ["require_debug_false"], "formatter": "plain"},
        "hpc_security_stderr": {"class": "logging.StreamHandler", "stream": "ext://sys.stderr", "level": "WARNING",
                                "filters": ["require_debug_false"], "formatter": "plain"},
    },
    "loggers": {
        "django.request": {"handlers": ["hpc_stderr"]},
        "django.security": {"handlers": ["hpc_security_stderr"]},
    },
}

# 메일은 로컬에서 보내지 않는다(본문만 확인). 운영은 SMTP이고 값은 환경 변수로만 받는다(아래).
EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
# 보내는 사람. 실제 주소는 저장소에 적지 않고 환경 변수로 넣는다.
DEFAULT_FROM_EMAIL = env("HPC_MAIL_FROM", "no-reply@example.org")
SERVER_EMAIL = DEFAULT_FROM_EMAIL
# 메일 본문에 넣는 사이트 주소(신청 상세 링크). 메일은 요청 밖(예약 작업)에서 만들기도 하므로 설정값으로 둔다.
HPC_SITE_URL = env("HPC_SITE_URL", "http://127.0.0.1:8098")
# 로컬 브라우저 흐름 시험 전용: DEBUG이고 HPC_EMAIL_FILE_PATH가 있을 때만 메일을 그 폴더에 파일로 쓴다(보내지 않는다).
if DEBUG and env("HPC_EMAIL_FILE_PATH", ""):
    EMAIL_BACKEND = "django.core.mail.backends.filebased.EmailBackend"
    EMAIL_FILE_PATH = env("HPC_EMAIL_FILE_PATH")
# 운영 발송은 SMTP다(지금 사이트도 SMTP, 사용자 확인 2026-11-24). HPC_SMTP_HOST가 있을 때만 켜진다.
# 서버 주소·계정·비밀번호는 환경 변수로만 넣고 저장소에 적지 않는다. 로컬 Docker에서는 넣지 않는다.
elif env("HPC_SMTP_HOST", ""):
    EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
    EMAIL_HOST = env("HPC_SMTP_HOST")
    EMAIL_PORT = int(env("HPC_SMTP_PORT", "587"))
    EMAIL_HOST_USER = env("HPC_SMTP_USER", "")
    EMAIL_HOST_PASSWORD = env("HPC_SMTP_PASSWORD", "")
    # 587은 STARTTLS, 465는 처음부터 TLS. 둘 중 하나만 켠다.
    EMAIL_USE_SSL = env("HPC_SMTP_SSL", "1" if EMAIL_PORT == 465 else "0") == "1"
    EMAIL_USE_TLS = not EMAIL_USE_SSL and env("HPC_SMTP_STARTTLS", "1") == "1"
    EMAIL_TIMEOUT = 20

# 이용신청(M3). 첨부·생성 문서는 웹에서 닿지 않는 비공개 폴더에 둔다(저장소·정적 파일 폴더 밖).
HPC_PRIVATE_DIR = env("HPC_PRIVATE_DIR", "/var/hpc/private")
# 공개 폴더(웹 서버가 직접 내는 곳). 파일 무결성 점검(core/integrity.py)이 낯선 항목·실행 파일·.htaccess를 본다.
# 따로 주지 않으면 운영처럼 HPC_STATIC_DIR(공개 폴더 아래 static/)을 준 때에만 그 부모로 잡는다. 로컬은 빈 값(보지 않는다).
# 보안 경보를 받을 주소(쉼표로 여러 개, P031 core/alerts.py). 환경 변수로만 정한다 — 관리 화면에서 바꿀 수 있으면
# 관리자 계정을 빼앗은 사람이 경보를 다른 곳으로 돌릴 수 있다. 비어 있으면 감사 기록만 남고 경보 메일은 가지 않는다.
HPC_ALERT_TO = [a.strip() for a in env("HPC_ALERT_TO", "").split(",") if a.strip()]
HPC_AUDIT_DAYS = int(env("HPC_AUDIT_DAYS", "180"))   # 보안 감사 기록 보관 기간(일)
HPC_WEBROOT = env("HPC_WEBROOT", str(STATIC_ROOT.parent) if env("HPC_STATIC_DIR", "") else "")
HPC_TEMPLATE_SOURCE = env("HPC_TEMPLATE_SOURCE", str(BASE_DIR / "applications" / "resources" / "application.hwpx"))
# 문서 변환 도구(RHWP)와 PDF 글꼴. 지금 사이트 runtime.php의 값과 같은 뜻이다.
HPC_RHWP_BIN = env("HPC_RHWP_BIN", HPC_PRIVATE_DIR + "/runtime/bin/rhwp")
HPC_FONT_DIR = env("HPC_FONT_DIR", HPC_PRIVATE_DIR + "/runtime/fonts")
HPC_FONT_SANS = env("HPC_FONT_SANS", "Noto Sans CJK KR")
HPC_FONT_SERIF = env("HPC_FONT_SERIF", "Noto Serif CJK KR")
HPC_FONT_MONO = env("HPC_FONT_MONO", "Noto Sans Mono CJK KR")
# 첨부 검사(M5). 검사기 경로를 정하면 그것만 쓴다(비우면 알려진 자리에서 clamscan을 찾는다). HPC_SCAN_DB는 시험용 서명 DB 폴더.
HPC_SCAN_BIN = env("HPC_SCAN_BIN", "")
HPC_SCAN_DB = env("HPC_SCAN_DB", "")
# 올리는 파일은 10MB까지(기능 목록 Q3). 양식의 다른 칸까지 더해 요청 전체는 넉넉히 받는다.
DATA_UPLOAD_MAX_MEMORY_SIZE = 4 * 1024 * 1024
# 올린 파일은 이 크기까지만 메모리에 두고 넘으면 임시 파일로 받는다(Django 기본값을 명시). 파일 크기 상한 10MB는 applications/config.py.
FILE_UPLOAD_MAX_MEMORY_SIZE = 2621440
# 한 요청의 양식 칸 수와 파일 수. 일괄 메일의 받는 사람 고르기가 1,000명까지라 칸 수는 그보다 넉넉히 둔다.
DATA_UPLOAD_MAX_NUMBER_FIELDS = 2000
DATA_UPLOAD_MAX_NUMBER_FILES = 10
# 예약 작업 기록 폴더(hpc_hourly가 5MB를 넘은 기록 파일을 한 벌만 남기고 돌린다). 기본은 비공개 폴더 옆의 logs/ — 없으면 아무것도 하지 않는다.
HPC_LOG_DIR = env("HPC_LOG_DIR", str(Path(HPC_PRIVATE_DIR).parent / "logs"))
# 한 시간에 보내는 메일의 전체 상한(대기열 메일 전부). Spacemail은 메일함마다 시간당 500통까지 받는다 — 가입 인증·비밀번호 재설정 몫을 남긴다.
HPC_MAIL_HOUR_MAX = int(env("HPC_MAIL_HOUR_MAX", "400"))
# 담당자 메일함(P022): 센터 문의 메일함을 관리 화면에서 읽고 답한다. 계정과 비밀번호가 둘 다 있어야 켜진다(없으면 동기화도 발송도 없다).
# 위의 발송 계정(HPC_SMTP_*, noreply)과는 다른 메일함이다. 값은 환경 변수로만 받는다.
HPC_MAILBOX = {
    "host": env("HPC_MAILBOX_HOST", "mail.spacemail.com"),
    "imap_port": int(env("HPC_MAILBOX_IMAP_PORT", "993")),
    "smtp_port": int(env("HPC_MAILBOX_SMTP_PORT", "587")),  # 587 = STARTTLS, 465 = SSL
    "user": env("HPC_MAILBOX_USER", ""),
    "password": env("HPC_MAILBOX_PASSWORD", ""),
    # DMARC 집계 리포트를 동기화 때 보관으로 옮길지(P027). 기본 켬, 0이면 끔
    "auto_report": env("HPC_MAILBOX_AUTO_REPORT", "1") != "0",
    "address": env("HPC_MAILBOX_ADDRESS", ""),  # 보내는 사람 주소. 비우면 계정 이름을 쓴다
    "name": env("HPC_MAILBOX_NAME", "슈퍼컴퓨팅센터"),  # 보내는 사람 표시 이름
}

# ── M7: 사용 교육·사용 모의(이메일 확인 회원 전용, P010·P011) ──────────────────────────────────────────
# 워드프레스의 「설정 > HPC 교육」 화면은 만들지 않았다. 값은 여기(환경 변수)로만 정한다.
# 실제 실행(Python·R을 학습자 브라우저 안에서 돌림): 켜려면 런타임 묶음(115MB, 저장소 밖)이 같은 사이트 경로에 놓여 있어야 한다.
#   HPC_TRAINING_LIVE=1, HPC_RUNTIME_URL=/hpc-runtime/v1/ (같은 사이트 경로만), HPC_RUNTIME_DIR=<그 묶음이 놓인 서버 폴더>
#   (묶음의 manifest.json·NOTICE.txt를 서버 파일에서 읽어 판·크기를 확인한다. 못 읽으면 꺼진 것으로 본다.)
HPC_TRAINING_LIVE = env("HPC_TRAINING_LIVE", "0") == "1"
HPC_RUNTIME_URL = env("HPC_RUNTIME_URL", "/hpc-runtime/v1/")
HPC_RUNTIME_DIR = env("HPC_RUNTIME_DIR", "")
# 시험 환경 전용 고리(data-test-hooks). 운영에서는 켜지 않는다.
HPC_TRAINING_TEST_HOOKS = env("HPC_TRAINING_TEST_HOOKS", "0") == "1"

# ── M7: AI 챗봇 ────────────────────────────────────────────────────────────────
# 워드프레스의 「설정 > 센터 AI 안내」 화면은 만들지 않았다. 값은 여기로만 정한다(운영 값: 2026-11-22 운영 내보내기의 hkc_settings).
# API 키는 환경 변수 HPC_GEMINI_API_KEY로만 받는다(파일에 적지 않는다). 없으면 화면은 「AI 연결을 준비 중입니다…」와 찾은 자료 링크만 낸다.
HPC_GEMINI_API_KEY = env("HPC_GEMINI_API_KEY", "")
HPC_CHAT = {
    "model": env("HPC_CHAT_MODEL", "gemini-3.1-flash-lite"),  # 예전 길(한 번 부르기)의 모델. 새 처리가 꺼져 있을 때와 색인이 빌 때 쓴다
    "answer_model": env("HPC_CHAT_ANSWER_MODEL", "gemini-3.8-flash"),  # 새 처리의 최종 답변(P020)
    "answer_thinking": env("HPC_CHAT_ANSWER_THINKING", "low"),  # 답변 모델의 사고 수준(3.8-flash는 minimal을 받지 않는다)
    "fast_model": env("HPC_CHAT_FAST_MODEL", "gemini-3.5-flash-lite"),  # 질의 확장·리랭킹(P020)
    "embed_model": env("HPC_CHAT_EMBED_MODEL", "gemini-embedding-001"),  # 색인·질문 임베딩, 768차원(P020)
    # 새 처리(권한별 근거 + 하이브리드 검색 + 리랭킹, P020). 꺼져 있으면(기본) 예전 길 그대로이고 임베딩 요청도 나가지 않는다.
    "pipeline": env("HPC_CHAT_PIPELINE", "0") == "1",
    "email": env("HPC_CHAT_EMAIL", "superfarm@su-pa-fa-mu.com"),  # 공개 문의 이메일
    "phone": env("HPC_CHAT_PHONE", ""),  # 공개 문의 전화
    "temporary": env("HPC_CHAT_TEMPORARY", "1") == "1",  # 임시 연락처 안내 표시
    "daily_limit": int(env("HPC_CHAT_DAILY_LIMIT", "100")),  # 사이트 전체 하루 AI 호출 수(1~1000, 서울 날짜 기준)
}
