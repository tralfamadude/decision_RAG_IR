import tempfile
import unittest
import json
import sqlite3
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from decisionrag.data import Node
from decisionrag.store import CorpusValidationError, open_corpus, publish_corpus


class CorpusStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "corpora"
        self.nodes = [
            Node(
                node_id="page-a",
                parent_id=None,
                kind="document",
                description="Replacing a membership card",
                order=0,
            ),
            Node(
                node_id="passage-a",
                parent_id="page-a",
                kind="passage",
                description="Replacement instructions",
                order=0,
                text="Request a replacement card at the membership desk.",
                source_id="original-passage-a",
            ),
        ]

    def test_published_corpus_preserves_source_evidence_after_reopen(self):
        revision = publish_corpus(self.root, "demo", self.nodes)

        with open_corpus(self.root, "demo") as corpus:
            self.assertEqual(corpus.revision, revision)
            self.assertEqual(corpus.children(None), [self.nodes[0]])
            self.assertEqual(corpus.children("page-a"), [self.nodes[1]])

        with open_corpus(self.root, "demo") as reopened:
            passage = reopened.get_node("passage-a")
            self.assertEqual(passage.text, self.nodes[1].text)
            self.assertEqual(passage.source_id, "original-passage-a")

    def test_new_revision_does_not_change_an_existing_reader(self):
        first_revision = publish_corpus(self.root, "demo", self.nodes)
        updated = [
            self.nodes[0],
            replace(self.nodes[1], text="Use the online replacement form."),
        ]

        with open_corpus(self.root, "demo") as existing_reader:
            second_revision = publish_corpus(self.root, "demo", updated)
            self.assertNotEqual(first_revision, second_revision)
            self.assertEqual(existing_reader.revision, first_revision)
            self.assertEqual(existing_reader.get_node("passage-a"), self.nodes[1])

            with open_corpus(self.root, "demo") as new_reader:
                self.assertEqual(new_reader.revision, second_revision)
                self.assertEqual(new_reader.get_node("passage-a"), updated[1])

    def test_invalid_build_leaves_active_revision_unchanged(self):
        revision = publish_corpus(self.root, "demo", self.nodes)
        invalid_inputs = {
            "duplicate IDs": self.nodes + [self.nodes[1]],
            "missing parent": [
                self.nodes[0],
                replace(self.nodes[1], parent_id="missing"),
            ],
            "cycle": [
                replace(self.nodes[0], parent_id="page-b"),
                replace(self.nodes[0], node_id="page-b", parent_id="page-a"),
                self.nodes[1],
            ],
        }

        for reason, nodes in invalid_inputs.items():
            with self.subTest(reason=reason):
                with self.assertRaises(CorpusValidationError):
                    publish_corpus(self.root, "demo", nodes)
                with open_corpus(self.root, "demo") as corpus:
                    self.assertEqual(corpus.revision, revision)
                    self.assertEqual(corpus.get_node("passage-a"), self.nodes[1])

    def test_corpus_identifier_cannot_escape_storage_root(self):
        with self.assertRaises(CorpusValidationError):
            publish_corpus(self.root, "../outside", self.nodes)

    def test_reader_rejects_unsafe_identifiers_and_active_revision(self):
        with self.assertRaises(CorpusValidationError):
            open_corpus(self.root, "../outside")
        publish_corpus(self.root, "demo", self.nodes)
        (self.root / "demo" / "ACTIVE").write_text("../../outside\n")
        with self.assertRaises(CorpusValidationError):
            open_corpus(self.root, "demo")

    def test_children_have_deterministic_source_order_and_id_ties(self):
        nodes = [
            replace(self.nodes[0], node_id="z", order=1),
            replace(self.nodes[0], node_id="b", order=0),
            replace(self.nodes[0], node_id="a", order=0),
        ]
        # Empty documents are not navigable branches; each needs evidence.
        nodes += [
            replace(self.nodes[1], node_id=f"p-{n.node_id}", parent_id=n.node_id,
                    source_id=f"source-{n.node_id}")
            for n in nodes.copy()
        ]
        publish_corpus(self.root, "demo", nodes)
        with open_corpus(self.root, "demo") as corpus:
            self.assertEqual([n.node_id for n in corpus.children(None)], ["a", "b", "z"])

    def test_empty_corpus_is_valid_and_published_database_is_read_only(self):
        revision = publish_corpus(self.root, "empty", [])
        with open_corpus(self.root, "empty") as corpus:
            self.assertEqual(corpus.children(None), [])
            self.assertIsNone(corpus.get_node("absent"))
            with self.assertRaisesRegex(sqlite3.OperationalError, "readonly"):
                corpus._connection.execute("DELETE FROM nodes")
        database = self.root / "empty" / "revisions" / revision / "corpus.sqlite3"
        with sqlite3.connect(database.as_uri() + "?mode=ro", uri=True) as connection:
            self.assertEqual(connection.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    def test_manifest_records_identity_hashes_and_build_inputs(self):
        options = dict(source_manifest={"dataset": "fixture-v1"}, build_config={"policy": "original"})
        revision = publish_corpus(self.root, "demo", self.nodes, **options)
        with open_corpus(self.root, "demo") as corpus:
            manifest = corpus.manifest
            self.assertEqual(manifest["corpus_id"], "demo")
            self.assertEqual(manifest["revision_id"], revision)
            self.assertEqual(manifest["schema_version"], 1)
            self.assertEqual(manifest["validation_status"], "validated")
            self.assertEqual(manifest["source_manifest"], options["source_manifest"])
            self.assertEqual(manifest["build_config"], options["build_config"])
            self.assertEqual(manifest["node_count"], 2)
        publish_corpus(self.root, "demo", list(reversed(self.nodes)), **options)
        with open_corpus(self.root, "demo") as corpus:
            self.assertEqual(corpus.manifest["hierarchy_hash"], manifest["hierarchy_hash"])
        publish_corpus(self.root, "demo", [self.nodes[0], replace(self.nodes[1], text="Changed")], **options)
        with open_corpus(self.root, "demo") as corpus:
            self.assertNotEqual(corpus.manifest["hierarchy_hash"], manifest["hierarchy_hash"])

    def test_failed_activation_preserves_previous_snapshot(self):
        revision = publish_corpus(self.root, "demo", self.nodes)
        with patch("decisionrag.store.os.replace", side_effect=OSError("activation failed")):
            with self.assertRaisesRegex(OSError, "activation failed"):
                publish_corpus(self.root, "demo", self.nodes)
        with open_corpus(self.root, "demo") as corpus:
            self.assertEqual(corpus.revision, revision)

    def test_reader_rejects_incompatible_manifest(self):
        revision = publish_corpus(self.root, "demo", self.nodes)
        path = self.root / "demo" / "revisions" / revision / "manifest.json"
        manifest = json.loads(path.read_text())
        manifest["schema_version"] = 999
        path.write_text(json.dumps(manifest))
        with self.assertRaises(CorpusValidationError):
            open_corpus(self.root, "demo")

    def test_invalid_evidence_and_nonuniform_depth_are_rejected(self):
        invalid_inputs = [
            [self.nodes[0]],
            [self.nodes[0], replace(self.nodes[1], text="")],
            [self.nodes[0], replace(self.nodes[1], source_id=None)],
            self.nodes + [replace(self.nodes[1], node_id="another")],
            self.nodes + [replace(self.nodes[1], node_id="child", parent_id="passage-a", source_id="child")],
            self.nodes + [replace(self.nodes[1], node_id="root-leaf", parent_id=None, source_id="root")],
        ]
        for nodes in invalid_inputs:
            with self.subTest(nodes=nodes), self.assertRaises(CorpusValidationError):
                publish_corpus(self.root, "demo", nodes)

    def test_source_ids_and_text_are_data_not_sql(self):
        passage = replace(self.nodes[1], node_id="'; DROP TABLE nodes; --", text="O'Brien\n原文", source_id="evidence/?#")
        publish_corpus(self.root, "demo", [self.nodes[0], passage])
        with open_corpus(self.root, "demo") as corpus:
            self.assertEqual(corpus.get_node(passage.node_id), passage)


if __name__ == "__main__":
    unittest.main()
