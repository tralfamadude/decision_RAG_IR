import math
import unittest

from decisionrag.baseline import BM25
from decisionrag.benchmark import summarize_rankings, paired_dialogue_intervals


class BaselineTests(unittest.TestCase):
    def test_bm25_matches_hand_calculated_term_frequency_and_length_normalization(self):
        index = BM25({"a": "card card", "b": "parking"})
        ranking = index.rank("CARD", k=10)
        self.assertEqual([row[0] for row in ranking], ["a", "b"])
        idf = math.log(1 + 1.5 / 1.5)
        self.assertAlmostEqual(ranking[0][1], idf * 2 * 2.2 / (2 + 1.2 * (0.25 + 0.75 * 2 / 1.5)))
        self.assertEqual(ranking[1][1], 0)

    def test_empty_corpus_and_out_of_vocabulary_ties_have_stable_ranks(self):
        self.assertEqual(BM25({}).rank("query", k=10), [])
        self.assertEqual(BM25({"z": "", "a": ""}).rank("unknown", k=10), [("a", 0.0), ("z", 0.0)])

    def test_failures_remain_in_labeled_denominator_and_unlabeled_are_counted(self):
        report = summarize_rankings({"good": ["a"], "failed": None, "unlabeled": []},
                                    {"good": {"a": 1}, "failed": {"b": 1}})
        self.assertEqual(report["attempted_queries"], 3)
        self.assertEqual(report["failed_queries"], 1)
        self.assertEqual(report["unlabeled_queries"], 1)
        self.assertEqual(report["metrics"]["1"]["recall"], 0.5)
        self.assertEqual(report["metrics"]["1"]["hit"], 0.5)

    def test_paired_bootstrap_resamples_whole_dialogues_and_includes_failures(self):
        left = {"q1": ["a"], "q2": None}
        right = {"q1": None, "q2": None}
        labels = {"q1": {"a": 1}, "q2": {"b": 1}}
        groups = {"q1": "one-dialogue", "q2": "one-dialogue"}
        intervals = paired_dialogue_intervals(left, right, labels, groups)
        self.assertEqual(intervals["1"], {"difference": 0.5, "low": 0.5, "high": 0.5, "queries": 2, "dialogues": 1})
        self.assertEqual(intervals, paired_dialogue_intervals(left, right, labels, groups))
        self.assertIsNone(paired_dialogue_intervals({}, {}, {}, {}))


if __name__ == "__main__":
    unittest.main()
