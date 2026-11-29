"""챗봇 검색 색인(결정 P020): 근거 글을 조각으로 나눠 MariaDB 표(ChatChunk)에 두고 임베딩을 붙인다. 별도의 벡터 DB는 쓰지 않는다.

- sources(): 색인에 넣을 글 전부와 그 등급. 등급 0은 search.documents()(지금까지의 공개 근거)와 같은 글이다.
- reindex(): 표를 원본에 맞춘다. 글자가 바뀐 조각만 다시 쓰고(임베딩을 비운다), 없어진 조각은 지운다. 그 뒤 임베딩이 빈 조각을
  한 번에 EMBED_PER_RUN개까지 채운다(키가 있고 새 처리가 켜져 있을 때만 — 꺼져 있으면 외부로 아무 요청도 나가지 않는다).
- load(): 검색이 쓰는 조각 목록. 프로세스 안에 통째로(등급 구분 없이) 한 번 올려 두고, 등급으로 거르는 일은 요청마다 한다.
"""
import hashlib
import json
import math
from array import array

from django.conf import settings
from django.db.models import Count, Max
from django.utils import timezone

from content.models import PUBLISH, Event, Faq, Notice
from core import pages
from qna import access as qna_access

from . import chunking, gemini, search
from .models import ChatChunk

EMBED_PER_RUN, EMBED_BATCH, EMBED_TIMEOUT = 200, 20, 20


def cfg(name, default=""):
    return settings.HPC_CHAT.get(name, default)


def pipeline_on():
    return bool(cfg("pipeline", False))


def embed_model():
    return cfg("embed_model", "gemini-embedding-001")


# ── 원본 ────────────────────────────────────────────────────────────────

def _training_html(page):
    """사용 교육·사용 모의 본문 파일(소제목이 살아 있는 HTML). 찾지 못하면 None."""
    from training import views as training_views

    try:
        listing = json.loads((training_views.PAGES_DIR / "manifest.json").read_text(encoding="utf-8"))
        for entry in listing.values():
            if isinstance(entry, dict) and entry.get("url") == page["url"] and entry.get("file"):
                return training_views.read_page(entry["file"])
    except (OSError, ValueError, KeyError, AttributeError):
        return None
    return None   # 사용 모의 안내처럼 본문 파일이 따로 없는 페이지는 뽑아 둔 글자를 쓴다


def _html(doc):
    """그 글의 본문 HTML(소제목으로 나누려고). 없으면 글자 그대로(줄바꿈이 문단 경계다)."""
    kind, _, raw = doc["key"].partition(":")
    number = int(raw)
    model = {"faq": Faq, "notice": Notice, "event": Event}.get(kind)
    if model is not None:
        row = model.objects.filter(pk=number).first()
        return row.body if row else None
    if kind == "page":
        page = pages.by_id(number)
        if page and pages.restricted(page):
            return _training_html(page)
        if page and page.get("body"):
            try:
                return pages.body(page)
            except OSError:
                return None
    return None


def sources():
    """[(등급, 글), …]. 글은 search의 문서 모양({key, title, text, url, kind, updated})이다."""
    rows = [(search.LEVEL_PUBLIC, doc) for doc in search.documents()]
    rows += [(search.LEVEL_MEMBER, doc) for doc in search.member_documents()]
    rows += [(search.LEVEL_FORUM, doc) for doc in search.forum_documents()]
    return rows


def _escape(text):
    """글자 그대로의 본문을 조각 나누기에 넣을 때(태그로 읽히지 않게)."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def desired():
    """원본에서 만든 조각 목록. [{doc_key, seq, access_level, kind, title, heading, url, content, content_hash, doc_updated}]"""
    wanted = []
    for level, doc in sources():
        html = _html(doc) if doc["kind"] not in (search.KIND_QNA, search.KIND_FORUM) else None
        pieces = chunking.chunks(doc["kind"], doc["title"], html) if html else []
        if not pieces:   # 본문 HTML이 없거나 비어 있으면 이미 뽑아 둔 글자로
            pieces = chunking.chunks(doc["kind"], doc["title"], _escape(doc["text"]).replace("\n", "<br>"))
        for seq, piece in enumerate(pieces):
            content = piece["content"]
            wanted.append({
                "doc_key": doc["key"], "seq": seq, "access_level": level, "kind": doc["kind"], "title": doc["title"][:200],
                "heading": piece["heading"][:250], "url": doc["url"][:300], "content": content, "doc_updated": str(doc["updated"])[:64],
                "content_hash": hashlib.sha256("|".join([str(level), doc["kind"], doc["url"], content]).encode()).hexdigest()})
    return wanted


# ── 임베딩 ──────────────────────────────────────────────────────────────

def pack(values):
    """값 목록을 길이 1로 맞춰 float32 묶음으로. 길이가 0이면 None."""
    norm = math.sqrt(sum(v * v for v in values))
    if not norm:
        return None
    return array("f", [v / norm for v in values]).tobytes()


def unpack(blob):
    vector = array("f")
    vector.frombytes(bytes(blob))
    return vector


def _embed_missing(limit):
    """임베딩이 비었거나 다른 모델로 만든 조각을 채운다. (채운 수, 실패한 묶음 수)"""
    key = settings.HPC_GEMINI_API_KEY
    if not key or not pipeline_on():
        return 0, 0
    model = embed_model()
    rows = list((ChatChunk.objects.filter(embedding__isnull=True) | ChatChunk.objects.exclude(embed_model=model)).order_by("pk")[:limit])
    done = failed = 0
    for start in range(0, len(rows), EMBED_BATCH):
        batch = rows[start:start + EMBED_BATCH]
        status, vectors = gemini.embed([row.content for row in batch], key, model, gemini.TASK_DOCUMENT, EMBED_TIMEOUT)
        if status != 200:
            failed += 1
            break   # 한도·연결 문제일 수 있다. 다음 실행 때 이어서 한다
        for row, values in zip(batch, vectors):
            blob = pack(values)
            if blob is None:
                continue
            ChatChunk.objects.filter(pk=row.pk, content_hash=row.content_hash).update(embedding=blob, embed_model=model)
            done += 1
    return done, failed


def reindex(embed=True, limit=EMBED_PER_RUN):
    """표를 원본에 맞춘다. 돌려주는 값: {"chunks", "written", "deleted", "embedded", "embed_failed", "pending"}"""
    wanted = {(row["doc_key"], row["seq"]): row for row in desired()}
    existing = {(key, seq): (pk, digest) for pk, key, seq, digest in ChatChunk.objects.values_list("pk", "doc_key", "seq", "content_hash")}
    now = timezone.now()
    written = 0
    for spot, row in wanted.items():
        current = existing.get(spot)
        if current and current[1] == row["content_hash"]:
            if ChatChunk.objects.filter(pk=current[0]).exclude(doc_updated=row["doc_updated"]).update(doc_updated=row["doc_updated"]):
                written += 1   # 글자는 같고 수정 표시만 달라진 경우(임베딩은 그대로 쓴다)
            continue
        fields = {**{k: v for k, v in row.items() if k not in ("doc_key", "seq")}, "embedding": None, "embed_model": "", "updated_at": now}
        ChatChunk.objects.update_or_create(doc_key=row["doc_key"], seq=row["seq"], defaults=fields)
        written += 1
    stale = [pk for spot, (pk, _digest) in existing.items() if spot not in wanted]
    deleted = ChatChunk.objects.filter(pk__in=stale).delete()[0] if stale else 0
    embedded, failed = _embed_missing(limit) if embed else (0, 0)
    pending = ChatChunk.objects.filter(embedding__isnull=True).count()
    if written or deleted or embedded:
        forget()
    return {"chunks": len(wanted), "written": written, "deleted": deleted, "embedded": embedded, "embed_failed": failed, "pending": pending}


# ── 읽기 ────────────────────────────────────────────────────────────────

_CACHE = {"stamp": None, "rows": []}


def forget():
    _CACHE["stamp"] = None


def _stamp():
    info = ChatChunk.objects.aggregate(n=Count("pk"), top=Max("pk"), at=Max("updated_at"))
    with_vectors = ChatChunk.objects.filter(embedding__isnull=False).count()
    return (info["n"], info["top"], info["at"], with_vectors)


def load():
    """색인 전체(등급 구분 없이). 조각은 dict: id, key, level, kind, title, heading, url, content, updated, vector(없으면 None).
    표가 달라졌을 때만 다시 읽는다. **돌려받은 목록은 요청마다 등급으로 걸러 써야 한다**(for_level)."""
    stamp = _stamp()
    if _CACHE["stamp"] != stamp:
        model = embed_model()
        rows = []
        for row in ChatChunk.objects.order_by("doc_key", "seq"):
            vector = unpack(row.embedding) if row.embedding and row.embed_model == model else None
            rows.append({"id": row.pk, "key": row.doc_key, "level": row.access_level, "kind": row.kind, "title": row.title,
                         "heading": row.heading, "url": row.url, "content": row.content, "updated": row.doc_updated, "vector": vector})
        _CACHE["rows"], _CACHE["stamp"] = rows, stamp
    return _CACHE["rows"]


def for_level(level):
    """그 등급이 볼 수 있는 조각만. 검색·임베딩 비교·리랭킹은 이 목록만 본다."""
    return [row for row in load() if row["level"] <= level]
