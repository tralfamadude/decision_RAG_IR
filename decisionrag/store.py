import hashlib
import json
import os
import re
import sqlite3
from collections import defaultdict, deque
from collections.abc import Iterable
from dataclasses import asdict
from pathlib import Path
from uuid import uuid4

from .data import Document, Node


SCHEMA_VERSION = 1


class CorpusValidationError(ValueError):
    pass


def _json(value) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _hash(value) -> str:
    return hashlib.sha256(_json(value).encode("utf-8")).hexdigest()


def _corpus_path(root: Path, corpus_id: str) -> Path:
    if not isinstance(corpus_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}", corpus_id):
        raise CorpusValidationError(f"Invalid corpus identifier: {corpus_id!r}")
    root = Path(root).resolve()
    path = root / corpus_id
    if path.resolve() != path:
        raise CorpusValidationError(f"Corpus directory must not be a symlink: {path}")
    return path


def validate_nodes(nodes: Iterable[Node], documents: Iterable[Document] = ()) -> None:
    nodes = list(nodes)
    documents = list(documents)
    document_ids = set()
    for document in documents:
        if any(not isinstance(value, str) or not value.strip() for value in asdict(document).values()):
            raise CorpusValidationError("Document fields must be nonempty strings")
        if document.source_id in document_ids:
            raise CorpusValidationError(f"Duplicate document ID: {document.source_id}")
        if not re.fullmatch(r"[0-9a-f]{64}", document.content_hash):
            raise CorpusValidationError(f"Invalid content hash for document: {document.source_id}")
        document_ids.add(document.source_id)

    by_id = {}
    evidence_ids = set()
    children = defaultdict(list)
    for node in nodes:
        if any(not isinstance(value, str) or not value.strip()
               for value in (node.node_id, node.kind, node.description)):
            raise CorpusValidationError("Node ID, kind, and description must be nonempty strings")
        if node.node_id in by_id:
            raise CorpusValidationError(f"Duplicate node ID: {node.node_id}")
        if node.parent_id is not None and (not isinstance(node.parent_id, str) or not node.parent_id):
            raise CorpusValidationError(f"Invalid parent ID for node: {node.node_id}")
        if type(node.order) is not int or node.order < 0:
            raise CorpusValidationError(f"Invalid source order for node: {node.node_id}")
        if not isinstance(node.section_path, tuple) or any(not isinstance(s, str) for s in node.section_path):
            raise CorpusValidationError(f"Invalid section path for node: {node.node_id}")
        if node.document_id is not None and node.document_id not in document_ids:
            raise CorpusValidationError(f"Unresolved document ID for node: {node.node_id}")
        if node.text is not None or node.source_id is not None or node.kind in {"passage", "abstract"}:
            if not isinstance(node.text, str) or not node.text.strip():
                raise CorpusValidationError(f"Missing evidence text for node: {node.node_id}")
            if not isinstance(node.source_id, str) or not node.source_id.strip():
                raise CorpusValidationError(f"Missing evidence ID for node: {node.node_id}")
            if node.source_id in evidence_ids:
                raise CorpusValidationError(f"Duplicate evidence ID: {node.source_id}")
            if documents and (node.document_id is None or not isinstance(node.source_locator, str)
                              or not node.source_locator.strip()):
                raise CorpusValidationError(f"Missing evidence provenance for node: {node.node_id}")
            evidence_ids.add(node.source_id)
        by_id[node.node_id] = node
        children[node.parent_id].append(node)

    for node in nodes:
        if node.parent_id is not None and node.parent_id not in by_id:
            raise CorpusValidationError(f"Missing parent {node.parent_id!r} for node: {node.node_id}")
        if node.text is not None and children[node.node_id]:
            raise CorpusValidationError(f"Evidence node has children: {node.node_id}")
        if node.text is None and not children[node.node_id]:
            raise CorpusValidationError(f"Branch has no evidence descendants: {node.node_id}")
    queue = deque((node, 0) for node in children[None])
    visited = set()
    depths = set()
    while queue:
        node, depth = queue.popleft()
        visited.add(node.node_id)
        if node.text is not None:
            depths.add(depth)
        queue.extend((child, depth + 1) for child in children[node.node_id])
    if len(visited) != len(nodes):
        raise CorpusValidationError("Hierarchy contains a cycle or unreachable nodes")
    if len(depths) > 1:
        raise CorpusValidationError("Evidence leaves must have uniform depth")


def _sync_directory(path: Path) -> None:
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def publish_corpus(
    root: Path,
    corpus_id: str,
    nodes: Iterable[Node],
    *,
    documents: Iterable[Document] = (),
    source_manifest: dict | None = None,
    build_config: dict | None = None,
) -> str:
    corpus_path = _corpus_path(root, corpus_id)
    nodes = sorted(nodes, key=lambda node: node.node_id)
    documents = sorted(documents, key=lambda document: document.source_id)
    validate_nodes(nodes, documents)
    revision = uuid4().hex
    manifest = {
        "corpus_id": corpus_id,
        "revision_id": revision,
        "schema_version": SCHEMA_VERSION,
        "validation_status": "validated",
        "source_manifest": source_manifest or {},
        "build_config": build_config or {},
        "config_hash": _hash(build_config or {}),
        "hierarchy_hash": _hash({"nodes": [asdict(n) for n in nodes],
                                 "documents": [asdict(d) for d in documents]}),
        "node_count": len(nodes),
        "document_count": len(documents),
    }
    manifest_text = _json(manifest) + "\n"
    revisions = corpus_path / "revisions"
    if revisions.resolve() != revisions:
        raise CorpusValidationError(f"Revision directory must not be a symlink: {revisions}")
    revision_path = revisions / revision
    revision_path.mkdir(parents=True)
    database = revision_path / "corpus.sqlite3"
    connection = sqlite3.connect(database)
    try:
        connection.executescript("""
            PRAGMA synchronous = FULL;
            PRAGMA foreign_keys = ON;
            CREATE TABLE documents (
                source_id TEXT PRIMARY KEY, title TEXT NOT NULL,
                source_locator TEXT NOT NULL, content_hash TEXT NOT NULL
            );
            CREATE TABLE nodes (
                node_id TEXT PRIMARY KEY, parent_id TEXT REFERENCES nodes(node_id)
                    DEFERRABLE INITIALLY DEFERRED,
                kind TEXT NOT NULL, description TEXT NOT NULL, source_order INTEGER NOT NULL,
                text TEXT, source_id TEXT UNIQUE, document_id TEXT REFERENCES documents(source_id),
                source_locator TEXT, section_path TEXT NOT NULL
            );
            CREATE INDEX nodes_parent_order ON nodes(parent_id, source_order, node_id);
        """)
        connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        with connection:
            connection.executemany("INSERT INTO documents VALUES (?, ?, ?, ?)",
                                   [(d.source_id, d.title, d.source_locator, d.content_hash) for d in documents])
            connection.executemany("INSERT INTO nodes VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", [
                (n.node_id, n.parent_id, n.kind, n.description, n.order, n.text, n.source_id,
                 n.document_id, n.source_locator, _json(n.section_path)) for n in nodes
            ])
        if connection.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise CorpusValidationError(f"Database integrity check failed: {database}")
    finally:
        connection.close()
    with database.open("rb") as stream:
        os.fsync(stream.fileno())
    with (revision_path / "manifest.json").open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(manifest_text)
        stream.flush()
        os.fsync(stream.fileno())
    _sync_directory(revision_path)
    _sync_directory(revisions)
    _sync_directory(corpus_path)
    _sync_directory(corpus_path.parent)
    active_temp = corpus_path / f".ACTIVE-{revision}"
    try:
        with active_temp.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(revision + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(active_temp, corpus_path / "ACTIVE")
        _sync_directory(corpus_path)
    finally:
        active_temp.unlink(missing_ok=True)
    return revision


class Corpus:
    def __init__(self, connection: sqlite3.Connection, manifest: dict):
        self._connection = connection
        self.manifest = manifest
        self.revision = manifest["revision_id"]

    @staticmethod
    def _node(row: sqlite3.Row) -> Node:
        values = dict(row)
        values["order"] = values.pop("source_order")
        values["section_path"] = tuple(json.loads(values["section_path"]))
        return Node(**values)

    def children(self, parent_id: str | None) -> list[Node]:
        rows = self._connection.execute(
            "SELECT * FROM nodes WHERE parent_id IS ? ORDER BY source_order, node_id", (parent_id,)
        )
        return [self._node(row) for row in rows]

    def get_node(self, node_id: str) -> Node | None:
        row = self._connection.execute("SELECT * FROM nodes WHERE node_id = ?", (node_id,)).fetchone()
        return self._node(row) if row else None

    def get_document(self, source_id: str) -> Document | None:
        row = self._connection.execute("SELECT * FROM documents WHERE source_id = ?", (source_id,)).fetchone()
        return Document(**dict(row)) if row else None

    def close(self) -> None:
        self._connection.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def open_corpus(root: Path, corpus_id: str) -> Corpus:
    corpus_path = _corpus_path(root, corpus_id)
    revision = (corpus_path / "ACTIVE").read_text(encoding="utf-8").strip()
    if not re.fullmatch(r"[0-9a-f]{32}", revision):
        raise CorpusValidationError(f"Invalid active revision in {corpus_path / 'ACTIVE'}")
    revision_path = corpus_path / "revisions" / revision
    if revision_path.resolve() != revision_path:
        raise CorpusValidationError(f"Revision path must not contain symlinks: {revision_path}")
    manifest_path = revision_path / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if (manifest.get("schema_version") != SCHEMA_VERSION
            or manifest.get("validation_status") != "validated"
            or manifest.get("corpus_id") != corpus_id
            or manifest.get("revision_id") != revision):
        raise CorpusValidationError(f"Incompatible or unvalidated manifest: {manifest_path}")
    database = revision_path / "corpus.sqlite3"
    connection = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)
    try:
        if connection.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION:
            raise CorpusValidationError(f"Incompatible database schema: {database}")
        connection.row_factory = sqlite3.Row
        return Corpus(connection, manifest)
    except BaseException:
        connection.close()
        raise
