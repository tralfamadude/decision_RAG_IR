import unittest

from decisionrag.multidoc2dial import prepare_corpus, prepare_dialogues, select_dialogues
from decisionrag.store import CorpusValidationError


def fixture_documents():
    return {"doc_data": {"ssa": {
        "source#1": {"title": "Membership#1", "doc_text": "Heading\nFirst body.\nSecond body.", "spans": {
            "1": {"id_sp": "1", "id_sec": "t0", "title": "Heading", "text_sp": "Heading\n",
                  "start_sp": 0, "end_sp": 8, "parent_titles": []},
            "2": {"id_sp": "2", "id_sec": "p1", "title": "Heading", "text_sp": "First body.\n",
                  "start_sp": 8, "end_sp": 20, "parent_titles": []},
            "3": {"id_sp": "3", "id_sec": "p2", "title": "Other", "text_sp": "Second body.",
                  "start_sp": 20, "end_sp": 32, "parent_titles": []},
        }},
        "source#2": {"title": "Membership#2", "doc_text": "Another part.", "spans": {
            "1": {"id_sp": "1", "id_sec": "p1", "title": "Part two", "text_sp": "Another part.",
                  "start_sp": 0, "end_sp": 13, "parent_titles": []},
        }},
    }}}


class MultiDocPreparationTests(unittest.TestCase):
    def test_structure_groups_merge_titles_and_preserve_exact_text_offsets(self):
        prepared = prepare_corpus(fixture_documents())
        self.assertEqual(prepared.counts, {"centers": 1, "documents": 2, "pages": 1, "passages": 3})
        leaves = [node for node in prepared.nodes if node.text is not None]
        self.assertEqual([node.text for node in leaves], ["Heading\nFirst body.\n", "Second body.", "Another part."])
        self.assertEqual([node.source_id for node in leaves], ["0", "1", "2"])
        self.assertEqual(prepared.span_to_evidence[("ssa", "source#1", "1")], "0")
        self.assertEqual(prepared.span_to_evidence[("ssa", "source#1", "2")], "0")
        self.assertEqual(len({node.parent_id for node in leaves}), 1)

    def test_bad_offsets_and_reference_counts_fail_validation(self):
        raw = fixture_documents()
        raw["doc_data"]["ssa"]["source#1"]["spans"]["2"]["text_sp"] = "altered"
        with self.assertRaises(CorpusValidationError):
            prepare_corpus(raw)
        with self.assertRaises(CorpusValidationError):
            prepare_corpus(fixture_documents(), expected_counts={"centers": 4, "documents": 488, "pages": 413, "passages": 4110})

    def test_untitled_passage_uses_document_description_without_rewriting_text(self):
        raw = fixture_documents()
        span = raw["doc_data"]["ssa"]["source#2"]["spans"]["1"]
        span["title"] = ""
        prepared = prepare_corpus(raw)
        leaf = next(node for node in prepared.nodes if node.source_id == "2")
        self.assertEqual(leaf.description, "Membership#2")
        self.assertEqual(leaf.text, "Another part.")

    def test_targets_exclude_current_response_annotations_and_future_turns(self):
        refs = [{"doc_id": "source#1", "id_sp": "2"}]
        turns = [
            {"role": "user", "turn_id": 1, "utterance": "observed user", "references": refs},
            {"role": "agent", "turn_id": 2, "utterance": "SECRET CURRENT ANSWER", "references": refs, "da": "respond_solution"},
            {"role": "agent", "turn_id": 3, "utterance": "agent continuation", "references": refs, "da": "respond_solution"},
            {"role": "user", "turn_id": 4, "utterance": "second question", "references": refs},
            {"role": "agent", "turn_id": 5, "utterance": "no answer", "references": refs, "da": "respond_no_solution"},
            {"role": "user", "turn_id": 6, "utterance": "third question", "references": refs},
            {"role": "agent", "turn_id": 7, "utterance": "SECRET FUTURE ANSWER", "references": refs, "da": "respond_solution"},
        ]
        raw = {"dial_data": {"ssa": [{"dial_id": "dialogue", "turns": turns}]}}
        prepared = prepare_corpus(fixture_documents())
        examples, labels = prepare_dialogues(raw, prepared, "demo")
        self.assertEqual([ex.turn_id for ex in examples], [1, 6])
        self.assertEqual(examples[0].query.query_id, "dialogue_1")
        self.assertEqual(examples[0].history, ())
        self.assertNotIn("SECRET CURRENT ANSWER", repr(examples[0]))
        self.assertNotIn("SECRET FUTURE ANSWER", repr(examples))
        self.assertFalse(hasattr(examples[0], "references"))
        self.assertEqual([label.evidence_id for label in labels], ["0", "0"])

    def test_unresolved_gold_fails_and_selection_is_stable_by_dialogue(self):
        refs = [{"doc_id": "source#1", "id_sp": "missing"}]
        raw = {"dial_data": {"ssa": [{"dial_id": "d", "turns": [
            {"role": "user", "turn_id": 1, "utterance": "query"},
            {"role": "agent", "turn_id": 2, "utterance": "answer", "da": "respond_solution", "references": refs},
        ]}]}}
        with self.assertRaises(CorpusValidationError):
            prepare_dialogues(raw, prepare_corpus(fixture_documents()), "demo")
        self.assertEqual(select_dialogues(["c", "a", "b"], 2), select_dialogues(["b", "c", "a"], 2))
        self.assertEqual(len(select_dialogues(["a", "b", "c"], 2)), 2)


if __name__ == "__main__":
    unittest.main()
