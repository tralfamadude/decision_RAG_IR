import math
import unittest

from decisionrag.evaluate import retrieval_metrics


class RetrievalMetricTests(unittest.TestCase):
    def test_recall_hit_and_ndcg_on_a_known_ranking(self):
        metrics = retrieval_metrics(["irrelevant", "a", "b"], {"a": 1, "b": 1}, k=2)

        self.assertEqual(metrics["recall"], 0.5)
        self.assertEqual(metrics["hit"], 1.0)
        self.assertAlmostEqual(
            metrics["ndcg"], (1 / math.log2(3)) / (1 + 1 / math.log2(3))
        )

    def test_empty_ranking_counts_as_zero_retrieved_evidence(self):
        self.assertEqual(
            retrieval_metrics([], {"a": 1}, k=10),
            {"recall": 0.0, "hit": 0.0, "ndcg": 0.0},
        )

    def test_duplicate_ids_do_not_count_as_multiple_hits(self):
        metrics = retrieval_metrics(["a", "a"], {"a": 1, "b": 1}, k=2)
        self.assertEqual(metrics["recall"], 0.5)
        self.assertAlmostEqual(metrics["ndcg"], 1 / (1 + 1 / math.log2(3)))

    def test_unlabeled_query_has_no_defined_retrieval_metrics(self):
        self.assertIsNone(retrieval_metrics(["a"], {}, k=10))

    def test_graded_ndcg_uses_linear_gains_and_ignores_nonpositive_qrels(self):
        metrics = retrieval_metrics(["b", "a", "c"], {"a": 3, "b": 1, "c": 0}, k=10)
        self.assertEqual(metrics["recall"], 1.0)
        self.assertAlmostEqual(metrics["ndcg"], (1 + 3 / math.log2(3)) / (3 + 1 / math.log2(3)))

    def test_invalid_cutoff_is_rejected(self):
        for k in [0, -1, 1.5, True]:
            with self.subTest(k=k), self.assertRaises(ValueError):
                retrieval_metrics(["a"], {"a": 1}, k=k)


if __name__ == "__main__":
    unittest.main()
