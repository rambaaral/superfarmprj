from django import template

register = template.Library()


@register.simple_tag(takes_context=True)
def my_applications(context):
    """마이페이지의 「나의 신청 내역」: 본인 신청 목록(담당자도 본인 것만). portal.php hpc_portal_applications(true)."""
    from .. import render

    return render.listing_html(render.Ctx(context["request"]), own_only=True)


@register.simple_tag
def hpc_ops_warnings():
    """관리 화면 첫 쪽의 예약 작업 경고(applications.ops.warnings). 읽다가 오류가 나도 첫 쪽은 그린다."""
    from .. import ops

    try:
        return ops.warnings()
    except Exception:  # noqa: BLE001
        return ["예약 작업 상태를 읽지 못했습니다."]


@register.filter
def hpc_reviewer(user):
    """심사 담당 이상(관리 화면 첫 쪽의 「이용신청 운영」 묶음을 보일지)."""
    from accounts import roles

    return roles.is_reviewer(user)


@register.filter
def hpc_site_admin(user):
    from accounts import roles

    return roles.is_site_admin(user)


@register.simple_tag(takes_context=True)
def hpc_dashboard(context):
    """관리 화면 첫 쪽의 운영 대시보드 값(결정 P021). 역할에 따라 보일 것만 담는다(applications.dashboard.build)."""
    from .. import dashboard

    request = context.get("request")
    return dashboard.build(getattr(request, "user", None), context.get("app_list") or [])
