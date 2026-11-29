"""AI 챗봇의 사용량 표(워드프레스 표 <접두어>hkc_usage). 질문·답 원문은 저장하지 않는다."""
from django.db import models


class Usage(models.Model):
    day = models.DateField("날짜(서울)", primary_key=True)  # PHP는 UTC 날짜였다. 기능 목록 F14: 서울 날짜
    calls = models.PositiveBigIntegerField("시도", default=0)
    input_tokens = models.PositiveBigIntegerField("입력 토큰", default=0)
    output_tokens = models.PositiveBigIntegerField("출력 토큰", default=0)  # 사고 토큰 포함
    failures = models.PositiveBigIntegerField("연결 실패", default=0)

    class Meta:
        verbose_name = "AI 챗봇 사용량"
        verbose_name_plural = "AI 챗봇 사용량"
        ordering = ["-day"]

    def __str__(self):
        return self.day.isoformat()


class ChatChunk(models.Model):
    """챗봇 검색 색인의 조각(결정 P020). 근거 글을 소제목·문단 단위로 나눈 것과 그 임베딩.

    access_level: 0 누구나(공개 글) / 1 이메일 확인 회원(사용 교육·사용 모의) / 2 포럼을 쓸 수 있는 사람(이용자 포럼).
    검색은 묻는 사람의 등급 이하인 조각만 읽고, 근거로 쓰기 직전에 원본을 다시 확인한다(search.still_allowed).
    색인은 chat.index.reindex()(명령 hpc_chat_reindex, 5분 예약 작업)가 맞춘다 — 글자가 바뀐 조각만 다시 임베딩한다.
    """

    doc_key = models.CharField("글", max_length=40, db_index=True)   # faq:12, notice:3, event:5, page:57, qna:9, forum:4
    seq = models.PositiveIntegerField("조각 순서")
    access_level = models.PositiveSmallIntegerField("등급", default=0, db_index=True)
    kind = models.CharField("종류", max_length=20)
    title = models.CharField("제목", max_length=200)
    heading = models.CharField("소제목", max_length=250, blank=True)
    url = models.CharField("주소", max_length=300)
    content = models.TextField("글자")            # 「[종류 > 제목 > 소제목]」 한 줄 + 본문
    content_hash = models.CharField(max_length=64)
    doc_updated = models.CharField(max_length=64)  # 원본의 수정 표시 — 근거로 쓰기 직전에 원본과 견준다
    embedding = models.BinaryField("임베딩", null=True, blank=True)   # float32 묶음(길이 1로 맞춘 것)
    embed_model = models.CharField(max_length=80, blank=True)
    updated_at = models.DateTimeField("바뀐 때")

    class Meta:
        verbose_name = "AI 챗봇 색인 조각"
        verbose_name_plural = "AI 챗봇 색인 조각"
        ordering = ["doc_key", "seq"]
        constraints = [models.UniqueConstraint(fields=["doc_key", "seq"], name="chat_chunk_doc_seq")]

    def __str__(self):
        return f"{self.doc_key}#{self.seq}"
