"""Download and prepare the pinned BEIR SciFact corpus without executing dataset code."""
import csv
import hashlib
import io
import json
import logging
import random
import zipfile
from dataclasses import replace
from pathlib import Path

import httpx

from .data import Document, Node
from .dense import encode_texts, rank_vectors


logger = logging.getLogger(__name__)
ARCHIVE_URL = 'https://public.ukp.informatik.tu-darmstadt.de/thakur/BEIR/datasets/scifact.zip'
ARCHIVE_SHA256 = '536e14446a0ba56ed1398ab1055f39fe852686ecad24a6306c80c490fa8e0165'
ARCHIVE_MD5 = '5f7d1de60b170fc8027bb7898e2efca1'
REFERENCE_COUNTS = {'corpus': 5183, 'queries': 1109, 'train': 809, 'test': 300,
                    'train_labels': 919, 'test_labels': 339}
SEED = 20261111
NOTICE = '''# SciFact dataset attribution and terms

David Wadden, Shanchuan Lin, Kyle Lo, Lucy Lu Wang, Madeleine van Zuylen,
Arman Cohan, and Hannaneh Hajishirzi. Fact or Fiction: Verifying Scientific
Claims. EMNLP 2020. https://aclanthology.org/2020.emnlp-main.609/

BEIR adaptation: Nandan Thakur, Nils Reimers, Andreas Rücklé, Abhishek
Srivastava, and Iryna Gurevych. BEIR. NeurIPS 2021. https://arxiv.org/abs/2104.08663

Upstream terms: https://github.com/allenai/scifact/blob/master/LICENSE.md
Claims and evidence annotations: CC BY 4.0, https://creativecommons.org/licenses/by/4.0/
Abstracts from S2ORC: ODC-By 1.0, https://opendatacommons.org/licenses/by/1-0/
The BEIR Hugging Face card separately declares CC-BY-SA-4.0 metadata:
https://huggingface.co/datasets/BeIR/scifact
The downloaded ZIP contains no license file. Retain these upstream notices;
this project's MIT license does not replace the dataset terms.
'''


def _verify(payload):
    """Reject an unrecognized snapshot before parsing or persisting downloaded data."""
    if hashlib.sha256(payload).hexdigest() != ARCHIVE_SHA256:
        raise ValueError('SciFact archive checksum mismatch; verify the official source before replacing the file')


def download_archive(path, *, client=None):
    """Fetch only the official HTTPS resource; never overwrite an existing archive."""
    path = Path(path)
    cached = path.exists()
    if path.exists():
        payload = path.read_bytes()
        _verify(payload)
    else:
        if client is None:
            with httpx.Client(timeout=60, follow_redirects=False) as owned:
                return download_archive(path, client=owned)
        response = client.get(ARCHIVE_URL, follow_redirects=False)
        response.raise_for_status()
        payload = response.content
        _verify(payload)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('xb') as stream:
            stream.write(payload)
    from datetime import datetime, timezone
    receipt = {'archive': str(path), 'url': ARCHIVE_URL, 'sha256': ARCHIVE_SHA256, 'bytes': len(payload),
               'verified_at_utc': datetime.now(timezone.utc).isoformat(), 'reused_existing_archive': cached}
    for target, content in ((path.with_suffix('.source.json'), json.dumps(receipt, indent=2) + '\n'),
                            (path.with_suffix('.NOTICE.md'), NOTICE)):
        if not target.exists():
            with target.open('x', encoding='utf-8', newline='\n') as stream:
                stream.write(content)
    return receipt


def read_archive(path, *, expected_counts=REFERENCE_COUNTS):
    """Validate exact evidence, unique IDs, split isolation, and every relevance reference."""
    payload = Path(path).read_bytes()
    _verify(payload)
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        def rows(name):
            """Read fixed members directly so ZIP paths never become filesystem paths."""
            result = {}
            for line in archive.read(f'scifact/{name}.jsonl').decode('utf-8').splitlines():
                row = json.loads(line)
                key = row['_id']
                if (not isinstance(key, str) or not key or key in result
                        or not isinstance(row['text'], str) or not row['text'].strip()):
                    raise ValueError(f'Invalid or duplicate SciFact {name} ID/text')
                if name == 'corpus' and (not isinstance(row.get('title'), str) or not row['title'].strip()):
                    raise ValueError('SciFact abstract must have its source title')
                result[key] = row
            return result
        documents = rows('corpus')
        query_rows = rows('queries')
        qrels = {}
        for split in ('train', 'test'):
            labels = {}
            stream = io.StringIO(archive.read(f'scifact/qrels/{split}.tsv').decode('utf-8'))
            reader = csv.DictReader(stream, delimiter='\t')
            if reader.fieldnames != ['query-id', 'corpus-id', 'score']:
                raise ValueError('Unexpected SciFact qrels header')
            for row in reader:
                query_id, evidence_id, grade = row['query-id'], row['corpus-id'], int(row['score'])
                if query_id not in query_rows or evidence_id not in documents or grade != 1:
                    raise ValueError('Unresolved or invalid SciFact qrel')
                if evidence_id in labels.setdefault(query_id, {}):
                    raise ValueError('Duplicate SciFact qrel')
                labels[query_id][evidence_id] = grade
            qrels[split] = labels
    if qrels['train'].keys() & qrels['test'].keys():
        raise ValueError('SciFact training and test query IDs overlap')
    if qrels['train'].keys() | qrels['test'].keys() != query_rows.keys():
        raise ValueError('SciFact query IDs and relevance splits differ')
    counts = {'corpus': len(documents), 'queries': len(query_rows),
              **{split: len(labels) for split, labels in qrels.items()},
              **{split + '_labels': sum(map(len, labels.values())) for split, labels in qrels.items()}}
    if any(counts[key] != value for key, value in expected_counts.items()):
        raise ValueError(f'SciFact reference count mismatch: {counts}')
    return documents, {key: row['text'] for key, row in query_rows.items()}, qrels


def select_training_ids(qrels):
    """Freeze 50 training claims; the first ten are the cost smoke sample."""
    return random.Random(SEED).sample(sorted(qrels), min(50, len(qrels)))


def construct_nodes(documents, assignments, representatives):
    """Build one cluster parent per abstract using corpus-only representative titles."""
    if assignments.keys() != documents.keys() or set(assignments.values()) != set(representatives):
        raise ValueError('Cluster assignments must cover every abstract exactly once')
    nodes, sources = [], []
    for cluster in sorted(representatives):
        ids = representatives[cluster]
        if not ids or len(set(ids)) != len(ids) or any(assignments.get(key) != cluster for key in ids):
            raise ValueError('Cluster representative IDs must be distinct members of that cluster')
        description = 'Scientific topic represented by these paper titles:\n' + '\n'.join(documents[key]['title'] for key in ids)
        nodes.append(Node(f'cluster:{cluster:03d}', None, 'topic', description, cluster))
    for order, key in enumerate(sorted(documents)):
        row = documents[key]
        locator = f'scifact:abstract:{key}'
        sources.append(Document(key, row['title'], locator, hashlib.sha256(row['text'].encode('utf-8')).hexdigest()))
        nodes.append(Node(f'abstract:{key}', f'cluster:{assignments[key]:03d}', 'abstract', row['title'], order,
                          text=row['text'], source_id=key, document_id=key, source_locator=locator))
    return nodes, sources


def cluster_vectors(ids, vectors, *, clusters=50):
    """Fit seeded k-means and select five nearest/farthest titles without query labels."""
    import numpy as np
    from sklearn.cluster import KMeans
    model = KMeans(n_clusters=clusters, random_state=SEED, n_init=10, max_iter=300, algorithm='lloyd')
    labels = model.fit_predict(np.asarray(vectors, dtype=np.float32))
    if len(set(labels.tolist())) != clusters:
        raise ValueError('K-means did not produce the requested nonempty clusters')
    assignments = dict(zip(ids, map(int, labels)))
    representatives = {}
    for cluster in range(clusters):
        members = [index for index, label in enumerate(labels) if label == cluster]
        distances = {index: float(np.linalg.norm(vectors[index] - model.cluster_centers_[cluster])) for index in members}
        near = sorted(members, key=lambda index: (distances[index], ids[index]))[:5]
        far = sorted(members, key=lambda index: (-distances[index], ids[index]))[:5]
        representatives[cluster] = list(dict.fromkeys(ids[index] for index in near + far))
    return assignments, representatives, {'clusters': clusters, 'seed': SEED, 'n_init': 10, 'max_iter': 300,
                                          'iterations': model.n_iter_, 'inertia': float(model.inertia_),
                                          'sizes': {str(key): int(sum(value == key for value in labels)) for key in range(clusters)}}


def _load_model(model_path):
    """Verify the pinned E5 snapshot and load local safetensors without remote code."""
    from transformers import AutoModel, AutoTokenizer
    from .dense import E5_REVISION, E5_WEIGHTS_SHA256
    model_path = Path(model_path)
    source = json.loads((model_path / 'source-manifest.json').read_text())
    if source['model'] != 'intfloat/e5-base-v2' or source['revision'] != E5_REVISION:
        raise ValueError('Expected the pinned E5-base-v2 source manifest')
    required = {'config.json', 'model.safetensors', 'tokenizer.json', 'tokenizer_config.json',
                'special_tokens_map.json', 'vocab.txt', 'README.md'}
    if set(source['files']) != required:
        raise ValueError('Unexpected E5 source manifest files')
    for name, record in source['files'].items():
        with (model_path / name).open('rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        if digest != record['sha256'] or name == 'model.safetensors' and digest != E5_WEIGHTS_SHA256:
            raise ValueError(f'E5 checksum mismatch: {model_path / name}')
    model = AutoModel.from_pretrained(model_path, local_files_only=True, trust_remote_code=False, use_safetensors=True)
    model.eval()
    tokenizer = AutoTokenizer.from_pretrained(model_path, local_files_only=True, trust_remote_code=False)
    return model, tokenizer, source


def prepare(archive_path, model_path, output, corpus_root):
    """Build corpus-only clusters and evaluate full-corpus lexical/dense baselines offline."""
    import importlib.metadata
    import platform
    import sys
    import time
    from datetime import datetime, timezone
    import numpy as np
    import torch
    from .baseline import BM25
    from .benchmark import _write_json, summarize_rankings
    from .store import publish_corpus, open_corpus
    output, corpus_root = Path(output), Path(corpus_root)
    documents, queries, qrels = read_archive(archive_path)
    output.mkdir(parents=True, mode=0o700)
    model, tokenizer, snapshot = _load_model(model_path)
    ids = sorted(documents)
    text = [documents[key]['title'] + '\n' + documents[key]['text'] for key in ids]
    started = time.perf_counter()
    torch.manual_seed(SEED)
    cluster_features, cluster_encoding = encode_texts(['query: ' + value for value in text], tokenizer, model)
    assignments, representatives, clustering = cluster_vectors(ids, cluster_features.numpy())
    cluster_seconds = time.perf_counter() - started
    _write_json(output / 'cluster-assignments.json', assignments)
    _write_json(output / 'cluster-representatives.json', representatives)
    np.save(output / 'cluster-vectors.npy', cluster_features.numpy(), allow_pickle=False)
    nodes, sources = construct_nodes(documents, assignments, representatives)
    source = {'url': ARCHIVE_URL, 'archive_sha256': ARCHIVE_SHA256, 'upstream_md5': ARCHIVE_MD5,
              'validated_at_utc': datetime.now(timezone.utc).isoformat(), 'counts': REFERENCE_COUNTS,
              'terms': {'claims': 'CC-BY-4.0 per allenai/scifact LICENSE.md',
                        'abstracts': 'ODC-By-1.0 per allenai/scifact LICENSE.md',
                        'beir_card': 'CC-BY-SA-4.0 metadata; retain separate upstream terms'},
              'attribution': 'Wadden et al., Fact or Fiction: Verifying Scientific Claims, EMNLP 2020; '
                             'Thakur et al., BEIR, NeurIPS 2021'}
    build = {'preparation_version': 1, 'e5_revision': snapshot['revision'], 'clustering': clustering,
             'cluster_prefix': 'query: ', 'description': 'Five nearest and five farthest distinct member titles',
             'evidence_unit': 'Exact full BEIR abstract text, with title in metadata'}
    revisions, hashes = {}, {}
    for name, selected in [('scifact', nodes), ('scifact-flat', [replace(node, parent_id=None) for node in nodes if node.text is not None])]:
        revisions[name] = publish_corpus(corpus_root, name, selected, documents=sources, source_manifest=source, build_config=build)
        with open_corpus(corpus_root, name) as corpus:
            hashes[name] = corpus.manifest['hierarchy_hash']
    selection = {'train': select_training_ids(qrels['train']), 'test': sorted(qrels['test'])}
    started = time.perf_counter()
    evidence_vectors, passage_encoding = encode_texts(['passage: ' + value for value in text], tokenizer, model)
    passage_seconds = time.perf_counter() - started
    np.save(output / 'passage-vectors.npy', evidence_vectors.numpy(), allow_pickle=False)
    index_start = time.perf_counter()
    index = BM25(dict(zip(ids, text)))
    index_seconds = time.perf_counter() - index_start
    report = {}
    for split, chosen in selection.items():
        examples = [{'query_id': key, 'text': queries[key]} for key in chosen]
        labels = {key: qrels[split][key] for key in chosen}
        started = time.perf_counter()
        bm25 = {row['query_id']: [key for key, _ in index.rank(row['text'], k=20)] for row in examples}
        bm25_seconds = time.perf_counter() - started
        started = time.perf_counter()
        query_vectors, query_encoding = encode_texts(['query: ' + row['text'] for row in examples], tokenizer, model)
        query_seconds = time.perf_counter() - started
        started = time.perf_counter()
        ordered = rank_vectors(ids, evidence_vectors, query_vectors, k=20)
        dense = {row['query_id']: [key for key, _ in ranking] for row, ranking in zip(examples, ordered)}
        ranking_seconds = time.perf_counter() - started
        for name, value in [('queries', examples), ('qrels', labels), ('bm25-rankings', bm25), ('e5-rankings', dense)]:
            _write_json(output / f'{split}-{name}.json', value)
        report[split] = {'bm25': summarize_rankings(bm25, labels), 'e5': summarize_rankings(dense, labels),
                         'bm25_seconds': bm25_seconds, 'query_encoding': query_encoding,
                         'query_encoding_seconds': query_seconds, 'dense_ranking_seconds': ranking_seconds}
    manifest = {'dataset': source, 'selection': selection, 'corpus_root': str(corpus_root.resolve()),
                'revisions': revisions, 'hierarchy_hashes': hashes, 'clustering': clustering,
                'model_snapshot': snapshot, 'cluster_encoding': cluster_encoding,
                'passage_encoding': passage_encoding, 'cluster_seconds': cluster_seconds,
                'passage_encoding_seconds': passage_seconds, 'bm25_index_seconds': index_seconds,
                'python': sys.version, 'platform': platform.platform(), 'cpu_threads': torch.get_num_threads(),
                'packages': {name: importlib.metadata.version(name) for name in
                             ('torch', 'numpy', 'transformers', 'safetensors', 'scikit-learn', 'scipy')},
                'code_hashes': {name: hashlib.sha256((Path(__file__).parent / name).read_bytes()).hexdigest()
                                for name in ('scifact.py', 'dense.py', 'baseline.py', 'evaluate.py', 'store.py')},
                'artifact_hashes': {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in output.iterdir()},
                'deviations': ['Independent BM25 Unicode tokenizer rather than BEIR Elasticsearch analysis.',
                               'E5 uses title newline abstract, 512-token right truncation, and exact cosine ranking.',
                               'Cluster features use query-prefixed corpus text; descriptions are extractive, not generated.']}
    _write_json(output / 'manifest.json', manifest)
    _write_json(output / 'baseline-report.json', report)
    return report


def add_arguments(parser):
    """Expose explicit download and offline preparation operations to either CLI."""
    commands = parser.add_subparsers(dest='scifact_command', required=True)
    download = commands.add_parser('download', help='Download and verify the pinned official SciFact archive')
    download.add_argument('--archive', type=Path, default=Path('data/raw/scifact/scifact.zip'))
    build = commands.add_parser('prepare', help='Build the hierarchy and matching BM25/E5 baselines offline')
    build.add_argument('--archive', type=Path, required=True)
    build.add_argument('--model-path', type=Path, required=True)
    build.add_argument('--output', type=Path, required=True, help='A new private artifact directory')
    build.add_argument('--corpus-root', type=Path, required=True)


def execute(args):
    """Run only the requested operation, with no credential reads or inference calls."""
    try:
        result = (download_archive(args.archive) if args.scifact_command == 'download'
                  else prepare(args.archive, args.model_path, args.output, args.corpus_root))
    except (OSError, ValueError, KeyError, zipfile.BadZipFile, httpx.HTTPError, ImportError) as error:
        logger.error('Cannot %s SciFact archive %s, model %s, output %s (%s); check the pinned archive, '
                     'optional benchmark dependencies, local E5 snapshot, and a new writable output directory',
                     args.scifact_command, args.archive, getattr(args, 'model_path', None),
                     getattr(args, 'output', None), type(error).__name__)
        return 1
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0


def main(argv=None):
    """Offer the same operations via python -m decisionrag.scifact."""
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    add_arguments(parser)
    return execute(parser.parse_args(argv))


if __name__ == '__main__':
    raise SystemExit(main())
