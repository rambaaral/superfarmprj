"""옛 단독 화면 주소(/?hpc_lab=1&view=…)를 새 화면으로 넘긴다. 화면 자체는 옮기지 않는다(기능 목록 3절).

GET만 넘긴다. 내려받기 주소에 실려 있던 확인값(_wpnonce)은 뗀다(F12). 옛 게시판 주소(view=board·qna)는 M6의 몫이라 건드리지 않는다.
"""
from urllib.parse import urlencode

from django.http import HttpResponsePermanentRedirect

VIEWS = {"apply": "/application/", "status": "/application-status/", "detail": "/application-status/",
         "download": "/application-status/"}


class LegacyLabUrlMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.method in ("GET", "HEAD") and request.path == "/" and "hpc_lab" in request.GET:
            view = request.GET.get("view", "status")
            if view in VIEWS:
                args = [(k, v) for k, v in request.GET.items() if k not in ("hpc_lab", "_wpnonce")]
                return HttpResponsePermanentRedirect(VIEWS[view] + ("?" + urlencode(args) if args else ""))
        return self.get_response(request)
