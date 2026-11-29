"""Hybrid retrieval over past tickets: keyword plus vector search, fused with RRF.

Steps (spec, "Retrieval steps"):

1. Clean the query: strip paths and numbers, keep the exception type and message.
2. Keyword search with PostgreSQL full-text search, top 20.
3. Vector search with pgvector cosine distance, top 20.
4. Merge both lists with reciprocal rank fusion and keep the top 5. Tickets without a
   resolution are kept but their fused score is multiplied by UNRESOLVED_WEIGHT.
5. Apply a confidence threshold. Below it, there is no good match.

RRF scores only say how two rankings agree, not how close a match is, so they cannot be
thresholded: the best of five unrelated tickets still ranks first. Confidence is therefore
computed separately from two absolute signals, the cosine similarity between query and ticket
embeddings and the share of the query's search terms the ticket contains. See
docs/decisions.md, entry 017.

The keyword query ORs the terms together. ANDing them (``plainto_tsquery``) would make a
long pasted error match nothing unless every word appears in one ticket.
"""

import re
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from typing import Literal

from sqlalchemy import Text, cast, func, select
from sqlalchemy.dialects.postgresql import TSQUERY
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from app.db.models import Resolution, Ticket
from app.services.embeddings import Embedder, embed_one
from app.services.search_index import SEARCH_CONFIG
from app.services.text_cleaning import clean_query

CANDIDATES_PER_LIST = 20
TOP_K = 5
RRF_K = 60
UNRESOLVED_WEIGHT = 0.7
# How confidence blends the two signals when both are available.
VECTOR_WEIGHT = 0.5
KEYWORD_WEIGHT = 0.5

Mode = Literal["hybrid", "keyword", "vector"]

# Words that make a chat question a question but say nothing about the error itself.
# Without this, "how did I fix it last time?" matches every ticket whose fix says "fix".
_QUESTION_WORDS = frozenset(
    """
    how what why when where which who whom whose did do does done doing i me my mine we our us
    you your fix fixed fixes fixing solve solved solving resolve resolved resolving last time
    times before previously previous again ever get got getting happen happened happens keep
    keeps kept show tell explain suggest suggestion please help issue problem error errors bug
    bugs thing something anything it this that there here is are was were be been can could
    should would will a an the of to in on for with about from
    """.split()  # noqa: SIM905 - a word list reads better as a block of text
)
_WORD = re.compile(r"[A-Za-z0-9_']+|[^A-Za-z0-9_'\s]+|\s+")


@dataclass
class Hit:
    ticket_id: int
    score: float
    confidence: float
    has_resolution: bool
    keyword_rank: int | None = None
    vector_rank: int | None = None
    similarity: float | None = None
    keyword_coverage: float | None = None


@dataclass
class RetrievalResult:
    query: str
    cleaned_query: str
    threshold: float
    hits: list[Hit] = field(default_factory=list)

    @property
    def matches(self) -> list[Hit]:
        """Hits at or above the confidence threshold, best first."""
        return [h for h in self.hits if h.confidence >= self.threshold]

    @property
    def best_confidence(self) -> float:
        return max((h.confidence for h in self.hits), default=0.0)


def drop_question_words(text: str) -> str:
    """Remove conversational filler, keeping identifiers, punctuation and quoted keys."""
    kept = [
        token
        for token in _WORD.findall(text)
        if token.isspace() or token.strip("'").lower() not in _QUESTION_WORDS
    ]
    return re.sub(r"\s+", " ", "".join(kept)).strip()


def prepare_query(query: str, *, clean: bool = True, question: bool = False) -> str:
    text = clean_query(query) if clean else query.strip()
    if question:
        text = drop_question_words(text) or text
    return text


def reciprocal_rank_fusion(rankings: Sequence[Sequence[int]], k: int = RRF_K) -> dict[int, float]:
    """score(d) = sum over rankings of 1 / (k + rank of d), ranks counted from 1."""
    scores: dict[int, float] = {}
    for ranking in rankings:
        for rank, ticket_id in enumerate(ranking, start=1):
            scores[ticket_id] = scores.get(ticket_id, 0.0) + 1.0 / (k + rank)
    return scores


def or_tsquery(text: str) -> ColumnElement:
    """plainto_tsquery parses and stems the words safely; its ANDs are then made ORs."""
    anded = cast(func.plainto_tsquery(SEARCH_CONFIG, text), Text)
    return cast(func.replace(anded, "&", "|"), TSQUERY)


def _filters(project_id: int | None, exclude: Collection[int]) -> list[ColumnElement[bool]]:
    conditions: list[ColumnElement[bool]] = []
    if project_id is not None:
        conditions.append(Ticket.project_id == project_id)
    if exclude:
        conditions.append(Ticket.id.not_in(list(exclude)))
    return conditions


def keyword_search(
    db: Session,
    text: str,
    *,
    project_id: int | None = None,
    exclude: Collection[int] = (),
    limit: int = CANDIDATES_PER_LIST,
) -> list[int]:
    query = or_tsquery(text)
    rank = func.ts_rank(Ticket.search_vector, query)
    rows = db.scalars(
        select(Ticket.id)
        .where(Ticket.search_vector.op("@@")(query), *_filters(project_id, exclude))
        .order_by(rank.desc(), Ticket.last_seen.desc(), Ticket.id.desc())
        .limit(limit)
    )
    return list(rows)


def vector_search(
    db: Session,
    vector: list[float],
    *,
    project_id: int | None = None,
    exclude: Collection[int] = (),
    limit: int = CANDIDATES_PER_LIST,
) -> list[int]:
    distance = Ticket.embedding.cosine_distance(vector)
    rows = db.scalars(
        select(Ticket.id)
        .where(Ticket.embedding.is_not(None), *_filters(project_id, exclude))
        .order_by(distance, Ticket.id.desc())
        .limit(limit)
    )
    return list(rows)


def _query_lexemes(db: Session, text: str) -> set[str]:
    lexemes = db.scalar(select(func.tsvector_to_array(func.to_tsvector(SEARCH_CONFIG, text))))
    return set(lexemes or [])


def _signals(
    db: Session, ids: list[int], vector: list[float] | None, lexemes: set[str]
) -> dict[int, tuple[float | None, float | None, bool]]:
    """(cosine similarity, keyword coverage, has a resolution) for each candidate."""
    has_resolution = (
        select(Resolution.id).where(Resolution.ticket_id == Ticket.id).exists().label("resolved")
    )
    columns = [Ticket.id, func.tsvector_to_array(Ticket.search_vector), has_resolution]
    if vector is not None:
        columns.append((1 - Ticket.embedding.cosine_distance(vector)).label("similarity"))
    rows = db.execute(select(*columns).where(Ticket.id.in_(ids))).all()
    signals: dict[int, tuple[float | None, float | None, bool]] = {}
    for row in rows:
        doc_lexemes = set(row[1] or [])
        coverage = len(lexemes & doc_lexemes) / len(lexemes) if lexemes else None
        similarity = row[3] if vector is not None else None
        signals[row[0]] = (
            None if similarity is None else max(0.0, min(1.0, float(similarity))),
            coverage,
            bool(row[2]),
        )
    return signals


def _confidence(similarity: float | None, coverage: float | None) -> float:
    if similarity is None and coverage is None:
        return 0.0
    if similarity is None:
        return coverage or 0.0
    if coverage is None:
        return similarity
    return VECTOR_WEIGHT * similarity + KEYWORD_WEIGHT * coverage


def retrieve(
    db: Session,
    embedder: Embedder,
    query: str,
    *,
    threshold: float,
    project_id: int | None = None,
    exclude: Collection[int] = (),
    top_k: int = TOP_K,
    mode: Mode = "hybrid",
    clean: bool = True,
    question: bool = False,
) -> RetrievalResult:
    """Find the past tickets most like ``query``.

    ``mode`` and ``clean`` exist so the evaluation can compare keyword-only, vector-only and
    hybrid search with and without query cleaning. ``question`` drops conversational words
    ("how did I fix...") from chat questions.
    """
    cleaned = prepare_query(query, clean=clean, question=question)
    result = RetrievalResult(query=query, cleaned_query=cleaned, threshold=threshold)
    if not cleaned:
        return result

    keyword_ids: list[int] = []
    vector_ids: list[int] = []
    vector: list[float] | None = None
    if mode in ("hybrid", "keyword"):
        keyword_ids = keyword_search(db, cleaned, project_id=project_id, exclude=exclude)
    if mode in ("hybrid", "vector"):
        vector = embed_one(embedder, cleaned)
        vector_ids = vector_search(db, vector, project_id=project_id, exclude=exclude)

    fused = reciprocal_rank_fusion([r for r in (keyword_ids, vector_ids) if r])
    if not fused:
        return result
    lexemes = _query_lexemes(db, cleaned) if mode != "vector" else set()
    signals = _signals(db, list(fused), vector, lexemes)
    keyword_rank = {tid: rank for rank, tid in enumerate(keyword_ids, start=1)}
    vector_rank = {tid: rank for rank, tid in enumerate(vector_ids, start=1)}

    hits: list[Hit] = []
    for ticket_id, score in fused.items():
        similarity, coverage, resolved = signals.get(ticket_id, (None, None, False))
        hits.append(
            Hit(
                ticket_id=ticket_id,
                score=score if resolved else score * UNRESOLVED_WEIGHT,
                confidence=round(_confidence(similarity, coverage), 4),
                has_resolution=resolved,
                keyword_rank=keyword_rank.get(ticket_id),
                vector_rank=vector_rank.get(ticket_id),
                similarity=None if similarity is None else round(similarity, 4),
                keyword_coverage=None if coverage is None else round(coverage, 4),
            )
        )
    hits.sort(key=lambda h: (-h.score, -h.confidence, -h.ticket_id))
    result.hits = hits[:top_k]
    return result
