"""이메일 키와 토큰 해시.

이메일 키는 소문자로 바꾸고 앞뒤 공백을 뗀 주소의 HMAC이다. 대소문자만 다른 주소는 같은 사람으로 본다.
(지금 사이트 membership.php의 hpcm_email_key와 같은 규칙. 비밀 재료만 이 사이트의 SECRET_KEY로 바뀐다.)
"""
import hashlib
import hmac
import re
import secrets

from django.conf import settings

HEX64 = re.compile(r"\A[a-f0-9]{64}\Z")


def _hmac(value):
    key = ("hpc.accounts|" + settings.SECRET_KEY).encode()
    return hmac.new(key, value.encode(), hashlib.sha256).hexdigest()


def normalize_email(email):
    return (email or "").strip().lower()


def email_key(email):
    return _hmac("email|" + normalize_email(email))


def scoped_key(scope, *parts):
    return _hmac("|".join([scope, *[str(p) for p in parts]]))


def new_token():
    return secrets.token_hex(32)


def token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def is_hex64(value):
    return isinstance(value, str) and bool(HEX64.match(value))
