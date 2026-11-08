import importlib.util
import unittest
from types import SimpleNamespace

from decisionrag.dense import e5_query_text, encode_texts, mean_pool, rank_vectors


class DenseTextTests(unittest.TestCase):
    def test_current_query_precedes_five_observed_turns_so_truncation_retains_it(self):
        example = SimpleNamespace(query=SimpleNamespace(text='current'),
                                  history=[SimpleNamespace(text=f'old{n}') for n in range(7)])
        self.assertEqual(e5_query_text(example), 'query: current\nold6\nold5\nold4\nold3\nold2')


@unittest.skipUnless(importlib.util.find_spec('torch'), 'Requires optional requirements-benchmark.txt')
class DenseVectorTests(unittest.TestCase):
    def test_pooling_masks_padding_and_normalizes_the_embedding(self):
        import torch
        hidden = torch.tensor([[[2., 0.], [0., 2.], [1000., 0.]]])
        result = mean_pool(hidden, torch.tensor([[1, 1, 0]]))
        torch.testing.assert_close(result, torch.tensor([[2 ** -.5, 2 ** -.5]]))

    def test_exact_full_corpus_cosine_ranking_has_stable_id_ties(self):
        import torch
        result = rank_vectors(['b', 'a', 'c'], torch.tensor([[1., 0.], [1., 0.], [0., 1.]]),
                              torch.tensor([[1., 0.]]), k=2)
        self.assertEqual(result, [[('a', 1.), ('b', 1.)]])

    def test_length_batched_encoding_retains_original_evidence_order(self):
        import torch

        class Tokenizer:
            def __call__(self, texts, **options):
                ids = [[1, 1, 1], [2], [3, 3]]
                return {'input_ids': ids, 'attention_mask': [[1] * len(row) for row in ids]}

            def pad(self, items, **options):
                size = max(len(item['input_ids']) for item in items)
                return {key: torch.tensor([item[key] + [0] * (size - len(item[key])) for item in items])
                        for key in ('input_ids', 'attention_mask')}

        class Model:
            config = SimpleNamespace(hidden_size=2)

            def __call__(self, input_ids, attention_mask):
                return SimpleNamespace(last_hidden_state=torch.stack([input_ids.float(), torch.ones_like(input_ids)], dim=-1))

        vectors, stats = encode_texts(['a', 'b', 'c'], Tokenizer(), Model())
        expected = torch.nn.functional.normalize(torch.tensor([[1., 1.], [2., 1.], [3., 1.]]), dim=1)
        torch.testing.assert_close(vectors, expected)
        self.assertEqual(stats['truncated_inputs'], 0)


if __name__ == '__main__':
    unittest.main()
