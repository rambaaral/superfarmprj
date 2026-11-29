"""비밀번호 재설정 양식. 새 비밀번호 규칙은 가입과 같다(15~128자, 확인란 일치. 문자 종류 검사 없음)."""
from django import forms
from django.contrib.auth.forms import PasswordResetForm, SetPasswordForm
from django.core.exceptions import ValidationError

from core import texts


class ResetRequestForm(PasswordResetForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        field = self.fields["email"]
        message = texts.text("tad44e6dcb53b34408098")  # 「올바른 이메일 주소를 입력해 주세요.」
        field.error_messages.update(required=message, invalid=message, max_length=message)


def _password_field():
    return forms.CharField(required=False, strip=False, widget=forms.PasswordInput(
        attrs={"autocomplete": "new-password", "minlength": 15, "maxlength": 128}))


class ResetSetPasswordForm(SetPasswordForm):
    new_password1 = _password_field()
    new_password2 = _password_field()

    def clean(self):
        password = self.cleaned_data.get("new_password1") or ""
        confirm = self.cleaned_data.get("new_password2") or ""
        if not 15 <= len(password) <= 128 or password != confirm:
            raise ValidationError(texts.text("t61852a68eb1cd640a2a4"))
        return forms.Form.clean(self)
