from dataclasses import dataclass


@dataclass(frozen=True)
class Document:
    source_id: str
    title: str
    source_locator: str
    content_hash: str


@dataclass(frozen=True)
class Node:
    node_id: str
    parent_id: str | None
    kind: str
    description: str
    order: int
    text: str | None = None
    source_id: str | None = None
    document_id: str | None = None
    source_locator: str | None = None
    section_path: tuple[str, ...] = ()


@dataclass(frozen=True)
class Query:
    query_id: str
    corpus_id: str
    text: str
    top_k: int


@dataclass(frozen=True)
class RelevanceLabel:
    query_id: str
    evidence_id: str
    grade: int


@dataclass(frozen=True)
class ConversationTurn:
    """An observed utterance without grounding annotations."""

    role: str
    text: str


@dataclass(frozen=True)
class RetrievalContext:
    """Explicit prior utterances and system-retrieved page memory."""

    history: tuple[ConversationTurn, ...] = ()
    recent_pages: tuple[str, ...] = ()
