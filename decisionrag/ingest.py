import hashlib
import json
from collections.abc import Iterable
from dataclasses import dataclass
from typing import TextIO

from .data import Document, Node, RelevanceLabel
from .store import CorpusValidationError, validate_nodes


NORMALIZATION_VERSION = 1


@dataclass(frozen=True)
class ImportedCorpus:
    documents: tuple[Document, ...]
    nodes: tuple[Node, ...]


def _text(record: dict, field: str) -> str:
    value = record[field]
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a nonempty string")
    return value


def import_jsonl(stream: TextIO) -> ImportedCorpus:
    documents = []
    nodes = []
    for line_number, line in enumerate(stream, start=1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
            if not isinstance(record, dict):
                raise ValueError("expected a document object")
            document_id = _text(record, "source_id")
            title = _text(record, "title")
            locator = _text(record, "source_locator")
            passages = record["passages"]
            if not isinstance(passages, list) or not passages:
                raise ValueError("passages must be a nonempty list")
            document_node_id = "document:" + document_id
            nodes.append(Node(document_node_id, None, "document", title, len(documents),
                              document_id=document_id, source_locator=locator))
            source_content = []
            for order, passage in enumerate(passages):
                if not isinstance(passage, dict):
                    raise ValueError("each passage must be an object")
                evidence_id = _text(passage, "source_id")
                text = _text(passage, "text")
                passage_locator = _text(passage, "source_locator")
                sections = passage["section_path"]
                if not isinstance(sections, list) or any(not isinstance(s, str) for s in sections):
                    raise ValueError("section_path must be a list of strings")
                nodes.append(Node("passage:" + evidence_id, document_node_id, "passage", text, order,
                                  text=text, source_id=evidence_id, document_id=document_id,
                                  source_locator=passage_locator, section_path=tuple(sections)))
                source_content.append({"source_id": evidence_id, "text": text,
                                       "source_locator": passage_locator, "section_path": sections})
            content = json.dumps({"title": title, "source_locator": locator, "passages": source_content},
                                 sort_keys=True, ensure_ascii=False, separators=(",", ":"))
            documents.append(Document(document_id, title, locator,
                                      hashlib.sha256(content.encode("utf-8")).hexdigest()))
        except (ValueError, KeyError, TypeError) as error:
            raise CorpusValidationError(f"Invalid normalized document at line {line_number}: {error}") from error
    validate_nodes(nodes, documents)
    return ImportedCorpus(tuple(documents), tuple(nodes))


def validate_qrels(labels: Iterable[RelevanceLabel], nodes: Iterable[Node]) -> None:
    evidence_ids = {node.source_id for node in nodes if node.text is not None}
    for label in labels:
        if label.evidence_id not in evidence_ids:
            raise CorpusValidationError(f"Unresolved evidence ID {label.evidence_id!r} for query {label.query_id!r}")
