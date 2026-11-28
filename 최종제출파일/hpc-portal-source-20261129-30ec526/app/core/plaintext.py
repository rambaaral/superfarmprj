"""HTML 본문에서 글자만 뽑는다. 챗봇 플러그인 search.php의 hkc_plain()을 옮겼다(Django에 기대지 않는 순수 함수).

- <script>·<style>은 내용까지 지운다.
- 문단·칸·목록·제목이 끝나는 곳과 <br>은 줄바꿈으로 바꾼다(챗봇이 줄 단위로 문단을 나눈다).
- 단축코드([hpc_…], [hkc_chat] 등)와 태그·주석을 지우고 글자 참조(&amp; 등)를 푼다.
본문 글자(core/data/pages.json의 text)와 챗봇 근거 글자가 모두 이 함수를 쓴다.
"""
import html
import re

_SCRIPT = re.compile(r"<(script|style)\b[^>]*>.*?</\1>", re.I | re.S)
_BREAK = re.compile(r"</(?:p|div|li|h[1-6])\s*>|<br\s*/?>", re.I)
# 지금 사이트에 등록돼 있던 단축코드 이름(워드프레스 strip_shortcodes는 등록된 이름만 지운다).
_SHORTCODE = re.compile(r"\[/?(?:hpc_[a-z_]+|hkc_chat|center_chatbot|kboard[a-z_]*)\b[^\]]*\]")
_TAG = re.compile(r"<!--.*?-->|<[^>]*>", re.S)
# PHP trim()이 떼는 글자: 빈칸·탭·줄바꿈·캐리지 리턴·NUL·세로 탭. 유니코드 공백(&nbsp; 등)은 떼지 않는다.
_TRIM = " \t\n\r" + chr(0) + chr(11)


def plain(text):
    text = _SCRIPT.sub("", text or "")
    text = _BREAK.sub("\n", text)
    text = _SHORTCODE.sub("", text)
    text = _TAG.sub("", text)
    return html.unescape(text.strip(_TRIM)).strip(_TRIM)
