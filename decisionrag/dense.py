"""Offline E5-base-v2 comparison on the frozen full-corpus MultiDoc2Dial pilot."""
import argparse
import hashlib
import importlib.metadata
import json
import platform
import sys
import time
from pathlib import Path

from .benchmark import _write_json, paired_dialogue_intervals, summarize_rankings
from .data import ConversationTurn, Query
from .dialogue import DialogueQuery
from .store import open_corpus


E5_REVISION = 'f52bf8ec8c7124536f0efb74aca902b2995e5bcd'
E5_WEIGHTS_SHA256 = 'd0d559c47d5f71b1d280b13b62a2657f3e3bc70c0786f9ab91a36545e6a8f693'
MAX_TOKENS = 512
BATCH_SIZE = 16


def e5_query_text(example):
    """Keep the current query first, then the five observed turns from newest to oldest."""
    return 'query: ' + '\n'.join([example.query.text, *(turn.text for turn in reversed(example.history[-5:]))])


def mean_pool(hidden, attention_mask):
    """Apply the model card's masked mean pooling and unit-length normalization."""
    import torch.nn.functional as functional
    hidden = hidden.masked_fill(~attention_mask[..., None].bool(), 0.)
    pooled = hidden.sum(dim=1) / attention_mask.sum(dim=1)[..., None]
    return functional.normalize(pooled, p=2, dim=1)


def encode_texts(texts, tokenizer, model):
    """Encode full inputs up to the documented model limit and count every truncation."""
    import torch
    lengths = [len(ids) for ids in tokenizer(texts, padding=False, truncation=False, verbose=False)['input_ids']]
    encoded = tokenizer(texts, padding=False, truncation=True, max_length=MAX_TOKENS)
    order = sorted(range(len(texts)), key=lambda index: (len(encoded['input_ids'][index]), index))
    vectors = torch.empty((len(texts), model.config.hidden_size))
    with torch.inference_mode():
        for start in range(0, len(order), BATCH_SIZE):
            indices = order[start:start + BATCH_SIZE]
            # Similar-length batches reduce CPU padding work; scatter preserves evidence IDs.
            batch = tokenizer.pad([{key: value[index] for key, value in encoded.items()} for index in indices],
                                  padding=True, return_tensors='pt')
            vectors[indices] = mean_pool(model(**batch).last_hidden_state, batch['attention_mask'])
    return vectors, {'inputs': len(texts), 'truncated_inputs': sum(length > MAX_TOKENS for length in lengths),
                     'maximum_untruncated_tokens': max(lengths), 'maximum_tokens': MAX_TOKENS, 'batch_size': BATCH_SIZE}


def rank_vectors(evidence_ids, evidence_vectors, query_vectors, *, k):
    """Search every evidence vector by cosine similarity, breaking ties by original ID."""
    scores = (query_vectors @ evidence_vectors.T).tolist()
    return [sorted(zip(evidence_ids, row), key=lambda item: (-item[1], item[0]))[:k] for row in scores]


def run(artifacts, model_path, output):
    """Load only pinned local safetensors; labels enter after ranking, never model inputs."""
    import torch
    from transformers import AutoModel, AutoTokenizer
    source = json.loads((model_path / 'source-manifest.json').read_text())
    if source['model'] != 'intfloat/e5-base-v2' or source['revision'] != E5_REVISION:
        raise ValueError(f'Expected the pinned E5 snapshot at {model_path}; verify source-manifest.json')
    for name, record in source['files'].items():
        with (model_path / name).open('rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        if digest != record['sha256'] or name == 'model.safetensors' and digest != E5_WEIGHTS_SHA256:
            raise ValueError(f'Model checksum mismatch: {model_path / name}; download the pinned snapshot again')
    output.mkdir(parents=True, mode=0o700)
    prepared = json.loads((artifacts / 'manifest.json').read_text())
    examples = {}
    for split in ('train', 'validation'):
        rows = json.loads((artifacts / f'{split}-queries.json').read_text())
        examples[split] = [DialogueQuery(row['dialogue_id'], row['turn_id'], Query(**row['query']),
                                        tuple(ConversationTurn(**turn) for turn in row['history'])) for row in rows]
        if [example.query.query_id for example in examples[split]] != prepared['selection'][split]['query_ids']:
            raise ValueError('Dense baseline query IDs differ from the frozen preparation manifest')
    evidence = {}
    with open_corpus(artifacts / 'corpora', 'multidoc2dial') as corpus:
        if corpus.revision != prepared['corpus_revision']:
            raise ValueError('Dense baseline corpus revision differs from frozen preparation')
        pending = corpus.children(None)
        while pending:
            node = pending.pop()
            if node.text is None:
                pending.extend(corpus.children(node.node_id))
            else:
                document = corpus.get_document(node.document_id)
                evidence[node.source_id] = document.title + '\n' + ' / '.join(node.section_path) + '\n' + node.text
    ids = sorted(evidence)
    model = AutoModel.from_pretrained(model_path, local_files_only=True, trust_remote_code=False, use_safetensors=True)
    model.eval()
    tokenizer = AutoTokenizer.from_pretrained(model_path, local_files_only=True, trust_remote_code=False)
    torch.manual_seed(20261103)
    manifest = {'model_snapshot': source, 'source_preparation': prepared,
                'device': 'cpu', 'cpu_threads': torch.get_num_threads(), 'dtype': 'float32',
                'maximum_tokens': MAX_TOKENS, 'batch_size': BATCH_SIZE, 'top_k': 20,
                'query_format': 'query: current user text, then five preceding utterances newest to oldest; right truncation retains the current query first.',
                'passage_format': 'passage: original title, heading path, full exact source text, identical evidence fields to BM25 before model truncation.',
                'ranking': 'Exact full-corpus cosine; no candidate pruning, fine-tuning, reranking, or query rewriting.',
                'code_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                'requirements_sha256': hashlib.sha256(Path('requirements-benchmark.txt').read_bytes()).hexdigest(),
                'packages': {name: importlib.metadata.version(name) for name in ('torch', 'transformers', 'numpy', 'safetensors')},
                'python': sys.version, 'platform': platform.platform()}
    _write_json(output / 'manifest.json', manifest)
    started = time.perf_counter()
    vectors, passage_stats = encode_texts(['passage: ' + evidence[key] for key in ids], tokenizer, model)
    report = {'passage_encoding': passage_stats, 'passage_encoding_seconds': time.perf_counter() - started, 'splits': {}}
    for split, selected in examples.items():
        began = time.perf_counter()
        queries, query_stats = encode_texts([e5_query_text(example) for example in selected], tokenizer, model)
        encoding_seconds = time.perf_counter() - began
        started = time.perf_counter()
        ordered = rank_vectors(ids, vectors, queries, k=20)
        ranking_seconds = time.perf_counter() - started
        rankings = {example.query.query_id: [key for key, _ in ranking] for example, ranking in zip(selected, ordered)}
        _write_json(output / f'{split}-rankings.json', rankings)
        _write_json(output / f'{split}-scores.json', {example.query.query_id: ranking for example, ranking in zip(selected, ordered)})
        qrels = json.loads((artifacts / f'{split}-qrels.json').read_text())
        baseline = {row['query_id']: [item['evidence_id'] for item in row['ranking']]
                    for row in json.loads((artifacts / f'{split}-bm25-rankings.json').read_text())}
        groups = {example.query.query_id: example.dialogue_id for example in selected}
        report['splits'][split] = {'summary': summarize_rankings(rankings, qrels), 'query_encoding': query_stats,
                                  'query_encoding_seconds': encoding_seconds, 'ranking_seconds': ranking_seconds,
                                  'paired_recall_minus_bm25': paired_dialogue_intervals(rankings, baseline, qrels, groups)}
    _write_json(output / 'report.json', report)
    return report


def main(argv=None):
    """Run the optional local baseline with explicit immutable artifact paths."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--artifacts', type=Path, required=True)
    parser.add_argument('--model-path', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args(argv)
    print(json.dumps(run(args.artifacts, args.model_path, args.output), indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
