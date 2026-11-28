"""Q&A 가상 자료(로컬·화면 비교용). 운영 비로그인 화면에서 본 공개 글 7건의 제목과, 그 가운데 두 건의 본문·답변이다.

글쓴이 표시 이름은 가상 이름이고(운영의 이름을 넣지 않는다) 회원 계정에는 묶지 않는다. 번호(pk)는 운영 주소와 같다.
여러 번 돌려도 같은 결과다.
"""
from datetime import datetime
from zoneinfo import ZoneInfo

from content.seed import load

from .models import VISIBLE, Question

KST = ZoneInfo("Asia/Seoul")


def run():
    for item in load("demo.json")["questions"]:
        when = datetime.strptime(item["date"], "%Y-%m-%d %H:%M").replace(tzinfo=KST)
        Question.objects.update_or_create(pk=item["id"], defaults={
            "author": None, "author_name": item["author_name"], "title": item["title"], "body": item["body"],
            "secret": bool(item["secret"]), "status": VISIBLE, "answer": item["answer"], "answer_version": 1 if item["answer"] else 0,
            "answered_at": when if item["answer"] else None, "views": item["views"], "created": when, "updated": when})
    return Question.objects.count()
