"""화면별 내용 보안 정책(CSP) 바꿔 끼우기. 사이트 기본 정책은 config/settings.py의 HPC_CSP_POLICY다."""
from django.conf import settings


def use_policy(response, policy):
    """응답에 이 정책을 사이트와 같은 모드(report/enforce/off)로 붙인다."""
    if settings.HPC_CSP_MODE == "enforce":
        response._csp_config = policy
    elif settings.HPC_CSP_MODE == "report":
        response._csp_ro_config = policy
    return response


def allow_inline_style(response, wasm=False):
    """인라인 스타일이 꼭 있어야 하는 화면(사용 교육 본문의 style 속성, 사용 모의의 xterm <style>)에만 'unsafe-inline'을 허용한다(2026-11-29)."""
    return use_policy(response, settings.HPC_CSP_SIM_POLICY if wasm else settings.HPC_CSP_TRAINING_POLICY)


def allow_wasm(response):
    """WASM을 쓰는 화면의 응답에 WASM 컴파일을 허용하는 정책을 붙인다(P031). 사이트와 같은 모드(report/enforce/off)를 따른다.

    Django의 CSP 미들웨어는 응답에 적힌 정책(_csp_config·_csp_ro_config)이 있으면 설정값 대신 그것을 낸다
    (csp_override 데코레이터와 같은 길. accounts.views.auth_headers도 이렇게 한다).
    """
    return use_policy(response, settings.HPC_CSP_WASM_POLICY)
