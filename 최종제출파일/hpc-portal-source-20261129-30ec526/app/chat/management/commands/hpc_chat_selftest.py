"""새 처리(결정 P020)가 쓰는 외부 AI 모델 셋을 한 번씩 실제로 불러 본다. **사람이 직접 돌릴 때만 요청이 나간다**(예약 작업·시험은 부르지 않는다).

    python manage.py hpc_chat_selftest

보내는 것은 정해진 가상 글자뿐이다(사이트의 글·질문은 보내지 않는다). 찍는 것은 모델 이름, 상태, 응답 틀이 맞는지, 벡터 길이,
사용량 표시가 있는지, 걸린 시간뿐이다(키와 응답 본문은 찍지 않는다). 사용량 표에는 적지 않는다.
모델 이름이 틀렸거나(404) 요청 틀을 받지 않으면(400) 여기서 드러난다 — 그때는 환경 변수(HPC_CHAT_*_MODEL)나 요청 틀을 고친 뒤 새 처리를 켠다.
"""
import time

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from chat import gemini, index, pipeline, service

QUESTION = "작업 제출은 어떻게 하나요?"
PASSAGES = [{"id": 1, "title": "가상 안내", "kind": "사이트 안내", "text": "[사이트 안내 > 가상 안내]\n작업은 qsub 명령으로 제출합니다."},
            {"id": 2, "title": "가상 공지", "kind": "공지", "text": "[공지 > 가상 공지]\n매월 첫째 주 화요일에 점검합니다."}]


class Command(BaseCommand):
    help = "AI 챗봇 새 처리의 모델 셋(경량·임베딩·답변)을 가상 글자로 한 번씩 불러 본다."

    def handle(self, *args, **options):
        key = settings.HPC_GEMINI_API_KEY
        if not key:
            raise CommandError("HPC_GEMINI_API_KEY가 없다.")
        cfg = settings.HPC_CHAT
        fast, answer = cfg.get("fast_model", cfg["model"]), cfg.get("answer_model", cfg["model"])
        ok = True

        def report(name, model, status, detail, began):
            nonlocal ok
            good = status == 200 and detail.pop("shape", True)
            ok = ok and good
            extra = " ".join(f"{k}={v}" for k, v in detail.items())
            self.stdout.write(f"{name} model={model} status={status} {'ok' if good else 'FAIL'} {extra} seconds={time.monotonic() - began:.1f}")

        began = time.monotonic()
        status, data = gemini.call(gemini.rewrite_body(QUESTION), key, fast, pipeline.T_REWRITE * 2)
        reply = pipeline._json_reply(data) if status == 200 else None
        report("rewrite", fast, status, {"shape": bool(reply and isinstance(reply.get("terms"), list)), "terms": len((reply or {}).get("terms") or []),
                                         "usage": bool((data or {}).get("usageMetadata"))}, began)

        began = time.monotonic()
        status, vectors = gemini.embed([QUESTION, PASSAGES[0]["text"]], key, index.embed_model(), gemini.TASK_DOCUMENT, 20)
        report("embed", index.embed_model(), status, {"shape": bool(vectors and len(vectors) == 2), "dimensions": len(vectors[0]) if vectors else 0}, began)

        began = time.monotonic()
        status, data = gemini.call(gemini.rerank_body(QUESTION, "작업 제출 방법", PASSAGES), key, fast, pipeline.T_RERANK * 2)
        reply = pipeline._json_reply(data) if status == 200 else None
        report("rerank", fast, status, {"shape": bool(reply and isinstance(reply.get("ids"), list)), "ids": (reply or {}).get("ids"),
                                        "usage": bool((data or {}).get("usageMetadata"))}, began)

        began = time.monotonic()
        status, data = gemini.call(gemini.answer_body(QUESTION, PASSAGES), key, answer, pipeline.T_ANSWER * 2)
        parsed = service._parse_answer(data, max_ids=pipeline.PASSAGES_MAX) if status == 200 else None
        report("answer", answer, status, {"shape": parsed is not None, "source_ids": (parsed or {}).get("source_ids"),
                                          "answer_chars": len((parsed or {}).get("answer") or ""), "usage": bool((data or {}).get("usageMetadata"))}, began)
        if not ok:
            raise CommandError("실패한 단계가 있다.")
