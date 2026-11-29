from django.apps import AppConfig


class CoreConfig(AppConfig):
    name = "core"
    verbose_name = "공통"

    def ready(self):
        from . import audit, checks  # noqa: F401  (DB 글자 집합 점검을 등록한다)

        audit.connect()   # 보안 감사 기록의 신호(로그인, 회원 권한·비밀번호·이메일, IP 규칙) — P031
