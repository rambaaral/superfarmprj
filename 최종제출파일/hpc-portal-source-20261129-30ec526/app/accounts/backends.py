from django.contrib.auth.backends import ModelBackend

from . import keys
from .models import User


class EmailBackend(ModelBackend):
    """이메일(대소문자 구분 없음) 또는 사용자명으로 로그인한다."""

    def authenticate(self, request, username=None, password=None, **kwargs):
        if not username or password is None:
            return None
        user = User.objects.filter(email_key=keys.email_key(username)).first()
        if user is None:
            # DB 대조 규칙은 대소문자·악센트·전각 차이를 무시한다. 그대로 두면 변형 입력마다 잠금 키가 달라
            # 같은 계정을 잠금 없이 시험할 수 있다(P031). 사용자명은 글자 그대로 같을 때만 받는다.
            found = User.objects.filter(username=username).first()
            user = found if found is not None and found.username == username else None
        if user is None:
            User().set_password(password)  # 없는 계정도 같은 시간이 걸리게 한다.
            return None
        return user if user.check_password(password) and self.user_can_authenticate(user) else None
