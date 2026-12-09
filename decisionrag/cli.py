"""Publish normalized snapshots and prepare downloadable benchmark corpora."""
import argparse
import hashlib
import io
import json
import logging
import sqlite3
from pathlib import Path

from .ingest import NORMALIZATION_VERSION, import_jsonl
from .store import publish_corpus
from . import scifact


logger = logging.getLogger(__name__)


def main(argv=None):
    """Validate a full input before atomically activating it; emit a JSON publication receipt."""
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    ingest = commands.add_parser('ingest', help='Replace a corpus with one complete normalized JSONL snapshot')
    ingest.add_argument('--input', type=Path, required=True)
    ingest.add_argument('--corpus-root', type=Path, required=True)
    ingest.add_argument('--corpus-id', required=True)
    scifact.add_arguments(commands.add_parser('scifact', help='Download or prepare the SciFact benchmark'))
    args = parser.parse_args(argv)
    if args.command == 'scifact':
        return scifact.execute(args)
    try:
        content = args.input.read_bytes()
        prepared = import_jsonl(io.StringIO(content.decode('utf-8')))
        revision = publish_corpus(args.corpus_root, args.corpus_id, prepared.nodes, documents=prepared.documents,
            source_manifest={'format': 'normalized-jsonl', 'sha256': hashlib.sha256(content).hexdigest()},
            build_config={'normalization_version': NORMALIZATION_VERSION})
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as error:
        logger.error('Cannot publish input %s to %s (%s); check UTF-8 JSONL fields/IDs, storage permissions, '
                     'and ACTIVE before retrying; publication may have completed if the final directory sync failed',
                     args.input, args.corpus_root / args.corpus_id, type(error).__name__)
        return 1
    print(json.dumps({'corpus_id': args.corpus_id, 'revision_id': revision,
                      'document_count': len(prepared.documents), 'node_count': len(prepared.nodes)}))
    return 0


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO, format='%(levelname)s %(name)s %(message)s')
    raise SystemExit(main())
