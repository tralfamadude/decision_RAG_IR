import hashlib
import random
import re
from dataclasses import dataclass
from urllib.parse import quote

from .data import ConversationTurn, Document, Node, Query, RelevanceLabel
from .dialogue import DialogueQuery
from .store import CorpusValidationError, validate_nodes


PREPARATION_VERSION = 1
REFERENCE_COUNTS = {"centers": 4, "documents": 488, "pages": 413, "passages": 4110}
CENTER_DESCRIPTIONS = {
    "ssa": "Social Security benefits, retirement, disability, and survivors.",
    "va": "Veterans Affairs benefits, health care, education, and services.",
    "dmv": "Motor vehicle registration, driver licensing, insurance, and road rules.",
    "studentaid": "Federal student financial aid, loans, grants, and repayment.",
}


@dataclass(frozen=True)
class MultiDocCorpus:
    """Prepared retrieval data and a separate original-span evidence mapping."""

    documents: tuple[Document, ...]
    nodes: tuple[Node, ...]
    span_to_evidence: dict[tuple[str, str, str], str]
    counts: dict[str, int]


def _structure_groups(spans: list[dict]) -> list[list[dict]]:
    """Match the upstream adjacent-section-or-title grouping without rewriting text."""
    groups = []
    previous = None
    for span in spans:
        same = previous and (previous["id_sec"] == span["id_sec"]
                             or previous["title"].strip() == span["title"].strip())
        if not same:
            groups.append([])
        groups[-1].append(span)
        previous = span
    return groups


def prepare_corpus(raw: dict, *, expected_counts: dict | None = None) -> MultiDocCorpus:
    """Preserve source order, global passage ordinals, exact slices, and span IDs."""
    documents, nodes, mapping, pages = [], [], {}, {}
    passage_id = 0
    for center_order, (domain, records) in enumerate(raw["doc_data"].items()):
        center_id = "center:" + domain
        nodes.append(Node(center_id, None, "category", CENTER_DESCRIPTIONS[domain], center_order))
        page_order = 0
        for document_id, record in records.items():
            text = record["doc_text"]
            locator = f"multidoc2dial://{domain}/{quote(document_id, safe='')}"
            documents.append(Document(document_id, record["title"], locator,
                                      hashlib.sha256(text.encode("utf-8")).hexdigest()))
            title = re.sub(r"#\d+$", "", record["title"])
            page_id = f"page:{domain}:{title}"
            if page_id not in pages:
                pages[page_id] = {"title": title, "parent": center_id, "order": page_order,
                                  "headings": [], "passages": 0}
                page_order += 1
            page = pages[page_id]
            spans = list(record["spans"].values())
            for span in spans:
                if text[span["start_sp"]:span["end_sp"]] != span["text_sp"]:
                    raise CorpusValidationError(f"Source span offsets do not resolve: {domain}/{document_id}/{span['id_sp']}")
            for group in _structure_groups(spans):
                start, end = group[0]["start_sp"], group[-1]["end_sp"]
                section_path = tuple(dict.fromkeys([parent["text"] for parent in group[0]["parent_titles"]]
                                                   + [group[0]["title"]]))
                page["headings"].extend(heading for heading in section_path if heading not in page["headings"])
                evidence_id = str(passage_id)
                description = " / ".join(section_path).strip() or record["title"]
                nodes.append(Node("passage:" + evidence_id, page_id, "passage", description,
                                  page["passages"], text=text[start:end], source_id=evidence_id,
                                  document_id=document_id, source_locator=f"{locator}#char={start}:{end}",
                                  section_path=section_path))
                for span in group:
                    mapping[(domain, document_id, span["id_sp"])] = evidence_id
                page["passages"] += 1
                passage_id += 1
    nodes.extend(Node(page_id, page["parent"], "document", page["title"] + "\n" + "\n".join(page["headings"]),
                      page["order"]) for page_id, page in pages.items())
    counts = {"centers": len(raw["doc_data"]), "documents": len(documents),
              "pages": len(pages), "passages": passage_id}
    if expected_counts is not None and counts != expected_counts:
        raise CorpusValidationError(f"MultiDoc2Dial counts differ: expected {expected_counts}, observed {counts}")
    validate_nodes(nodes, documents)
    return MultiDocCorpus(tuple(documents), tuple(nodes), mapping, counts)


def prepare_dialogues(raw: dict, corpus: MultiDocCorpus, corpus_id: str) -> tuple[tuple[DialogueQuery, ...], tuple[RelevanceLabel, ...]]:
    """Use the official target filter and keep current answers/gold outside queries."""
    examples, labels = [], []
    for domain, dialogues in raw["dial_data"].items():
        for dialogue in dialogues:
            observed = []
            turns = dialogue["turns"]
            for index, turn in enumerate(turns):
                target = turns[index + 1] if index + 1 < len(turns) else None
                if (turn["role"] == "user" and target is not None and target["role"] == "agent"
                        and target["da"] != "respond_no_solution"):
                    query_id = f"{dialogue['dial_id']}_{turn['turn_id']}"
                    query = Query(query_id, corpus_id, turn["utterance"], 20)
                    examples.append(DialogueQuery(dialogue["dial_id"], turn["turn_id"], query, tuple(observed[-5:])))
                    evidence = set()
                    for reference in target["references"]:
                        key = (domain, reference["doc_id"], reference["id_sp"])
                        if key not in corpus.span_to_evidence:
                            raise CorpusValidationError(f"Unresolved grounding span for query {query_id}: {key}")
                        evidence.add(corpus.span_to_evidence[key])
                    if len(evidence) != 1:
                        raise CorpusValidationError(f"Expected one structure passage for query {query_id}, observed {len(evidence)}")
                    labels.append(RelevanceLabel(query_id, next(iter(evidence)), 1))
                observed.append(ConversationTurn(turn["role"], turn["utterance"]))
    return tuple(examples), tuple(labels)


def select_dialogues(dialogue_ids, count: int, seed: int = 20261103) -> tuple[str, ...]:
    """Freeze complete-dialogue sampling independently of source traversal order."""
    return tuple(sorted(random.Random(seed).sample(sorted(set(dialogue_ids)), count)))
