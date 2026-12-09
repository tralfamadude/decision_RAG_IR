"""SciFact preparation preserves benchmark IDs and never executes archive code."""
import hashlib
import importlib.util
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from dataclasses import replace
from unittest.mock import patch

import httpx

from decisionrag.scifact import download_archive, read_archive, construct_nodes, select_training_ids
from decisionrag.store import publish_corpus, open_corpus


def archive_bytes(*, corpus=None, queries=None, train=None, test=None):
    """Build a tiny original fixture with the official BEIR member layout."""
    documents = corpus if corpus is not None else [
        {'_id': 'a', 'title': 'Cell biology', 'text': 'Exact first sentence.\nSecond sentence.'},
        {'_id': 'b', 'title': 'Astronomy', 'text': 'An unrelated abstract.'},
        {'_id': 'c', 'title': 'Cell study', 'text': 'A second cell abstract.'}]
    claims = queries if queries is not None else [
        {'_id': '1', 'text': 'A training claim.'}, {'_id': '2', 'text': 'Another training claim.'},
        {'_id': '3', 'text': 'A test claim.'}]
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, 'w') as archive:
        for name, rows in [('corpus', documents), ('queries', claims)]:
            archive.writestr(f'scifact/{name}.jsonl', '\n'.join(json.dumps(row) for row in rows))
        archive.writestr('scifact/qrels/train.tsv', train or 'query-id\tcorpus-id\tscore\n1\ta\t1\n2\tc\t1\n')
        archive.writestr('scifact/qrels/test.tsv', test or 'query-id\tcorpus-id\tscore\n3\ta\t1\n3\tc\t1\n')
        archive.writestr('../must-not-extract.py', 'raise RuntimeError("never execute")')
    return stream.getvalue()


class SciFactArchiveTests(unittest.TestCase):
    """Verify downloaded bytes before publication and validate benchmark references."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.payload = archive_bytes()
        self.digest = hashlib.sha256(self.payload).hexdigest()
        self.pin = patch('decisionrag.scifact.ARCHIVE_SHA256', self.digest)
        self.pin.start()
        self.addCleanup(self.pin.stop)

    def load(self, payload=None):
        """Read an authenticated fixture using small expected reference counts."""
        data = self.payload if payload is None else payload
        path = self.root / 'fixture.zip'
        path.write_bytes(data)
        with patch('decisionrag.scifact.ARCHIVE_SHA256', hashlib.sha256(data).hexdigest()):
            return read_archive(path, expected_counts={'corpus': 3, 'queries': 3, 'train': 2, 'test': 1})

    def test_download_verifies_before_writing_and_reuses_only_valid_existing_file(self):
        """A wrong response cannot replace a trusted local archive."""
        calls = []
        def handle(request):
            calls.append(str(request.url))
            self.assertEqual(request.url.scheme, 'https')
            return httpx.Response(200, content=self.payload)
        path = self.root / 'raw' / 'scifact.zip'
        with httpx.Client(transport=httpx.MockTransport(handle)) as client:
            download_archive(path, client=client)
            download_archive(path, client=client)
        self.assertEqual(path.read_bytes(), self.payload)
        self.assertEqual(len(calls), 1)
        source = json.loads(path.with_suffix('.source.json').read_text())
        self.assertEqual(source['sha256'], self.digest)
        notice = path.with_suffix('.NOTICE.md').read_text()
        self.assertIn('CC BY 4.0', notice)
        self.assertIn('ODC-By 1.0', notice)
        with httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, content=b'wrong'))) as client:
            with self.assertRaisesRegex(ValueError, 'checksum'):
                download_archive(self.root / 'bad.zip', client=client)
        self.assertFalse((self.root / 'bad.zip').exists())
        path.write_bytes(b'damaged')
        with self.assertRaisesRegex(ValueError, 'checksum'):
            download_archive(path)
        self.assertEqual(path.read_bytes(), b'damaged')

    def test_reader_preserves_exact_text_multiple_qrels_and_split_membership(self):
        """Gold labels stay in a separate return value and no member is extracted."""
        documents, queries, qrels = self.load()
        self.assertEqual(documents['a']['text'], 'Exact first sentence.\nSecond sentence.')
        self.assertEqual(qrels['test'], {'3': {'a': 1, 'c': 1}})
        self.assertEqual(queries['3'], 'A test claim.')
        self.assertFalse((self.root / 'must-not-extract.py').exists())

    def test_unknown_evidence_duplicate_ids_and_overlapping_splits_are_rejected(self):
        """Corrupt references cannot produce a misleading benchmark."""
        for payload in [archive_bytes(test='query-id\tcorpus-id\tscore\n3\tmissing\t1\n'),
                        archive_bytes(corpus=[{'_id': 'a', 'title': 'x', 'text': 'x'}] * 3),
                        archive_bytes(test='query-id\tcorpus-id\tscore\n1\ta\t1\n')]:
            with self.subTest(payload_sha=hashlib.sha256(payload).hexdigest()):
                with self.assertRaises(ValueError):
                    self.load(payload)

    def test_reader_rejects_unpinned_archive_and_unexpected_reference_counts(self):
        path = self.root / 'bad.zip'
        path.write_bytes(b'wrong')
        with self.assertRaisesRegex(ValueError, 'checksum'):
            read_archive(path)
        path.write_bytes(self.payload)
        with self.assertRaisesRegex(ValueError, 'count'):
            read_archive(path, expected_counts={'corpus': 99})

    def test_tree_and_flat_snapshots_keep_identical_evidence_and_exactly_one_parent(self):
        """Only corpus assignments and representative titles determine the hierarchy."""
        documents, _, _ = self.load()
        nodes, sources = construct_nodes(documents, {'a': 0, 'b': 1, 'c': 0}, {0: ['a', 'c'], 1: ['b']})
        leaves = [node for node in nodes if node.text is not None]
        self.assertEqual(sorted(node.source_id for node in leaves), ['a', 'b', 'c'])
        self.assertEqual(len({node.node_id for node in leaves}), 3)
        self.assertEqual({node.parent_id for node in leaves}, {'cluster:000', 'cluster:001'})
        self.assertIn('Cell study', nodes[0].description)
        flat = [replace(node, parent_id=None) for node in leaves]
        for name, snapshot in [('tree', nodes), ('flat', flat)]:
            publish_corpus(self.root, name, snapshot, documents=sources)
            with open_corpus(self.root, name) as corpus:
                self.assertEqual(corpus.get_node('abstract:a').text, documents['a']['text'])
                self.assertEqual(corpus.get_document('a').title, 'Cell biology')

    def test_training_selection_is_deterministic_and_independent_of_test_ids(self):
        qrels = {str(number): {'a': 1} for number in range(60)}
        selected = select_training_ids(qrels)
        self.assertEqual(len(selected), 50)
        self.assertEqual(selected, select_training_ids(dict(reversed(list(qrels.items())))))
        self.assertEqual(len(set(selected[:10])), 10)


@unittest.skipUnless(importlib.util.find_spec('sklearn'),
                     'Requires optional requirements-benchmark.txt')
class SciFactClusteringTests(unittest.TestCase):
    """A fixed corpus yields stable complete assignments and serializable audit metadata."""

    def test_seeded_clustering_covers_all_members_and_records_json_metadata(self):
        from decisionrag.scifact import cluster_vectors
        import numpy as np
        ids = [str(index) for index in range(12)]
        vectors = np.asarray([[index / 100, 1] for index in range(6)] +
                             [[1, index / 100] for index in range(6)], dtype=np.float32)
        first = cluster_vectors(ids, vectors, clusters=2)
        second = cluster_vectors(ids, vectors, clusters=2)
        self.assertEqual(first, second)
        assignments, representatives, stats = first
        self.assertEqual(assignments.keys(), set(ids))
        self.assertEqual(len(set(assignments[key] for key in ids[:6])), 1)
        self.assertNotEqual(assignments['0'], assignments['6'])
        self.assertEqual(set(sum(representatives.values(), [])), set(ids))
        self.assertEqual(sum(stats['sizes'].values()), 12)
        json.dumps(stats, allow_nan=False)


@unittest.skipUnless(importlib.util.find_spec('torch'), 'Requires optional requirements-benchmark.txt')
class SciFactPreparationTests(unittest.TestCase):
    """Prepare both service revisions and identical offline baseline query populations."""

    setUp = SciFactArchiveTests.setUp
    load = SciFactArchiveTests.load

    def test_preparation_publishes_tree_flat_and_full_population_baselines(self):
        from decisionrag.scifact import prepare
        import torch
        payload = self.root / 'source.zip'
        payload.write_bytes(self.payload)
        def encode(texts, tokenizer, model):
            return torch.tensor([[1., index + 1.] for index in range(len(texts))]), {'inputs': len(texts)}
        assignments = {'a': 0, 'b': 1, 'c': 0}
        with patch('decisionrag.scifact.read_archive', return_value=self.load()), \
             patch('decisionrag.scifact._load_model', return_value=(None, None, {'revision': 'fixture'})), \
             patch('decisionrag.scifact.encode_texts', side_effect=encode), \
             patch('decisionrag.scifact.cluster_vectors', return_value=(assignments, {0: ['a', 'c'], 1: ['b']}, {})):
            report = prepare(payload, self.root / 'model', self.root / 'prepared', self.root / 'corpora')
        self.assertEqual(report['test']['bm25']['attempted_queries'], 1)
        self.assertEqual(report['test']['e5']['attempted_queries'], 1)
        for name in ('scifact', 'scifact-flat'):
            with open_corpus(self.root / 'corpora', name) as corpus:
                self.assertEqual(corpus.get_node('abstract:a').text, 'Exact first sentence.\nSecond sentence.')
        manifest = json.loads((self.root / 'prepared' / 'manifest.json').read_text())
        self.assertEqual(manifest['selection']['test'], ['3'])
        self.assertEqual(set(manifest['selection']['train']), {'1', '2'})
        self.assertNotIn('qrels', json.dumps(manifest['clustering']))
