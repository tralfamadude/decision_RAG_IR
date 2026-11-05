import io
import json
import tempfile
import unittest
from pathlib import Path

from decisionrag.data import Query, RelevanceLabel
from decisionrag.ingest import import_jsonl, validate_qrels
from decisionrag.store import CorpusValidationError, open_corpus, publish_corpus


class NormalizedImportTests(unittest.TestCase):
    def setUp(self):
        self.record = {
            "source_id": "doc/original",
            "title": "Membership",
            "source_locator": "https://example.org/membership",
            "passages": [
                {"source_id": "span-01", "text": "  Exact source.\n原文\n",
                 "source_locator": "https://example.org/membership#replacement",
                 "section_path": ["Cards", "Replacement"]},
                {"source_id": "span-02", "text": "  Exact source.\n原文\n",
                 "source_locator": "https://example.org/membership#other",
                 "section_path": []},
            ],
        }

    def load(self, records):
        return import_jsonl(io.StringIO("\n".join(json.dumps(r) for r in records)))

    def test_import_round_trip_preserves_provenance_and_distinct_evidence(self):
        imported = self.load([self.record])
        self.assertEqual(len(imported.documents), 1)
        self.assertEqual(len(imported.nodes), 3)
        document = imported.documents[0]
        self.assertEqual(document.source_id, self.record["source_id"])
        self.assertEqual(len(document.content_hash), 64)
        with tempfile.TemporaryDirectory() as directory:
            publish_corpus(Path(directory), "demo", imported.nodes, documents=imported.documents)
            with open_corpus(Path(directory), "demo") as corpus:
                self.assertEqual(corpus.get_document(document.source_id), document)
                page = corpus.children(None)[0]
                passages = corpus.children(page.node_id)
                self.assertEqual([p.source_id for p in passages], ["span-01", "span-02"])
                self.assertEqual(passages[0].text, self.record["passages"][0]["text"])
                self.assertEqual(passages[0].document_id, document.source_id)
                self.assertEqual(passages[0].section_path, ("Cards", "Replacement"))
                self.assertEqual(passages[0].source_locator, self.record["passages"][0]["source_locator"])

    def test_document_hash_changes_with_source_text(self):
        original = self.load([self.record]).documents[0].content_hash
        self.record["passages"][0]["text"] = "Changed text"
        self.assertNotEqual(self.load([self.record]).documents[0].content_hash, original)

    def test_invalid_record_reports_line_number(self):
        for invalid in ["{", "[]", '{"source_id":"missing-fields"}']:
            with self.subTest(invalid=invalid), self.assertRaisesRegex(CorpusValidationError, "line 2"):
                import_jsonl(io.StringIO(json.dumps(self.record) + "\n" + invalid))

    def test_duplicate_document_or_evidence_ids_are_rejected(self):
        with self.assertRaises(CorpusValidationError):
            self.load([self.record, self.record])
        self.record["passages"][1]["source_id"] = "span-01"
        with self.assertRaises(CorpusValidationError):
            self.load([self.record])

    def test_qrels_are_separate_and_unresolved_ids_are_rejected(self):
        query = Query(query_id="q1", corpus_id="demo", text="How to replace a card?", top_k=10)
        labels = [RelevanceLabel(query_id=query.query_id, evidence_id="span-01", grade=1)]
        imported = self.load([self.record])
        validate_qrels(labels, imported.nodes)
        self.assertFalse(hasattr(query, "labels"))
        with self.assertRaisesRegex(CorpusValidationError, "missing-evidence"):
            validate_qrels([RelevanceLabel("q1", "missing-evidence", 1)], imported.nodes)


if __name__ == "__main__":
    unittest.main()
