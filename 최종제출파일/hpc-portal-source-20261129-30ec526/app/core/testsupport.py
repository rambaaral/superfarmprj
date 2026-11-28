"""시험 도우미: 옛 워드프레스 화면 사본(testdata의 live-*.html, m7-live-frames.json)을 지금 이름으로 옮겨 견준다(P025).

사본 파일은 운영 기록이라 고치지 않는다. 2026-11-26에 화면에서 뺀 워드프레스 이름(wp-…, kboard-…, body 클래스 몇 개)을
화면 쪽과 같은 규칙으로 바꾼 뒤 견준다.
"""
import re

_WP = re.compile(r"(?<![A-Za-z0-9_/])wp-")
_KB = re.compile(r"(?<![A-Za-z0-9_])kboard-")


def modern_markup(text):
    text = text.replace(" wp-block-group-is-layout-flow", "").replace(" wp-block-details-is-layout-flow", "")
    text = text.replace("wp-embed-responsive wp-theme-hpc-portal-pages ", "").replace("wp-singular ", "")
    text = text.replace('"kboard_content"', '"hpc-board-content"').replace('name="hpc-board-content"', 'name="content"')
    text = text.replace("kboard_list_sort", "sort")
    return _KB.sub("hpc-board-", _WP.sub("hpc-", text))
