from urllib.parse import quote

from accounts.views import logout_token

from . import assets
from .menus import menus_for


def portal(request):
    """공통 틀(base.html)이 쓰는 값. 계정 메뉴 규칙은 테마 header.php와 같다."""
    user = getattr(request, "user", None)
    logged_in = bool(user and user.is_authenticated)
    return {
        "asset_v": assets.version(),  # 자체 CSS·JS 주소의 ?v= (core/assets.py)
        "menus": menus_for(request),
        "account": {
            "logged_in": logged_in,
            "is_staff": bool(logged_in and user.is_staff),
            "my_page_url": "/my-page/",
            # 운영: /my-page/?redirect_to=<마이페이지 절대 주소>.
            "login_url": "/my-page/?redirect_to=" + quote(request.build_absolute_uri("/my-page/"), safe=""),
            "join_url": "/join/",
            # 세션에 묶인 확인값을 싣는다(링크 모양은 운영과 같고, 남이 만든 링크로는 로그아웃되지 않는다).
            "logout_url": "/logout/" + ("?token=" + logout_token(request) if logged_in else ""),
            "admin_url": "/manage/",
        },
    }
