"""Operator ingestion uses explicit files, preserves source identity, and fails safely."""
import hashlib
import io
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from decisionrag.cli import main
from decisionrag.store import open_corpus


EXAMPLES = Path(__file__).resolve().parents[1] / 'examples'


class IngestCLITests(unittest.TestCase):
    """Exercise publication through the operator-facing command without credentials or inference."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / 'corpora'

    def ingest(self, source):
        """Capture the command's machine-readable publication receipt."""
        output = io.StringIO()
        with redirect_stdout(output):
            status = main(['ingest', '--input', str(source), '--corpus-root', str(self.root), '--corpus-id', 'demo'])
        return status, output.getvalue()

    def test_cli_publishes_exact_evidence_and_records_source_digest(self):
        """The receipt and persisted manifest identify the same validated snapshot."""
        source = EXAMPLES / 'demo-v1.jsonl'
        status, output = self.ingest(source)
        self.assertEqual(status, 0)
        receipt = json.loads(output)
        with open_corpus(self.root, 'demo') as corpus:
            self.assertEqual(receipt, {'corpus_id': 'demo', 'revision_id': corpus.revision,
                                      'document_count': 2, 'node_count': 5})
            self.assertEqual(corpus.get_node('passage:replacement').text,
                             'Request a replacement card at the membership desk.')
            self.assertEqual(corpus.manifest['source_manifest'], {
                'format': 'normalized-jsonl', 'sha256': hashlib.sha256(source.read_bytes()).hexdigest()})
            self.assertEqual(corpus.manifest['build_config'], {'normalization_version': 1})

    def test_update_is_a_complete_snapshot_and_survives_a_new_process(self):
        """Omitted documents/passages disappear while stable IDs retain their updated source text."""
        first = json.loads(self.ingest(EXAMPLES / 'demo-v1.jsonl')[1])
        second = json.loads(self.ingest(EXAMPLES / 'demo-v2.jsonl')[1])
        self.assertNotEqual(first['revision_id'], second['revision_id'])
        code = ('from pathlib import Path; from decisionrag.store import open_corpus; '
                'c=open_corpus(Path(__import__("sys").argv[1]),"demo"); '
                'assert c.get_node("document:parking") is None; '
                'assert c.get_node("passage:hours") is None; '
                'assert c.get_node("passage:booking") is not None; '
                'assert c.get_node("passage:replacement").text.startswith("Use the online"); '
                'print(c.revision); c.close()')
        result = subprocess.run([sys.executable, '-c', code, str(self.root)], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), second['revision_id'])

    def test_invalid_or_missing_input_preserves_active_revision_and_logs_the_path(self):
        """Operator errors name the input without dumping potentially private malformed records."""
        revision = json.loads(self.ingest(EXAMPLES / 'demo-v1.jsonl')[1])['revision_id']
        invalid = Path(self.temp.name) / 'invalid.jsonl'
        invalid.write_text('{"source_id":"private-document"}\n', encoding='utf-8')
        for source in (invalid, Path(self.temp.name) / 'missing.jsonl'):
            with self.subTest(source=source), self.assertLogs('decisionrag.cli', level='ERROR') as logs:
                status, output = self.ingest(source)
            self.assertEqual(status, 1)
            self.assertEqual(output, '')
            self.assertIn(str(source), '\n'.join(logs.output))
            self.assertNotIn('private-document', '\n'.join(logs.output))
            with open_corpus(self.root, 'demo') as corpus:
                self.assertEqual(corpus.revision, revision)

    def test_activation_failure_reports_storage_path_and_keeps_previous_revision(self):
        """A publication failure cannot turn a previously valid corpus into an empty replacement."""
        revision = json.loads(self.ingest(EXAMPLES / 'demo-v1.jsonl')[1])['revision_id']
        with patch('decisionrag.store.os.replace', side_effect=OSError('private-error')):
            with self.assertLogs('decisionrag.cli', level='ERROR') as logs:
                status, output = self.ingest(EXAMPLES / 'demo-v2.jsonl')
        self.assertEqual((status, output), (1, ''))
        self.assertIn(str(self.root / 'demo'), '\n'.join(logs.output))
        self.assertNotIn('private-error', '\n'.join(logs.output))
        with open_corpus(self.root, 'demo') as corpus:
            self.assertEqual(corpus.revision, revision)

    def test_empty_snapshot_is_explicitly_published_as_empty(self):
        """An empty input intentionally replaces the complete corpus with no documents."""
        self.ingest(EXAMPLES / 'demo-v1.jsonl')
        source = Path(self.temp.name) / 'empty.jsonl'
        source.write_text('', encoding='utf-8')
        status, output = self.ingest(source)
        self.assertEqual(status, 0)
        self.assertEqual(json.loads(output)['document_count'], 0)
        with open_corpus(self.root, 'demo') as corpus:
            self.assertEqual(corpus.children(None), [])

    def test_database_write_failure_reports_input_and_storage_without_a_traceback(self):
        """SQLite write failures need the same actionable operator error as filesystem failures."""
        with patch('decisionrag.cli.publish_corpus', side_effect=sqlite3.OperationalError('private-error')):
            with self.assertLogs('decisionrag.cli', level='ERROR') as logs:
                status, output = self.ingest(EXAMPLES / 'demo-v1.jsonl')
        self.assertEqual((status, output), (1, ''))
        self.assertIn(str(self.root / 'demo'), '\n'.join(logs.output))
        self.assertIn(str(EXAMPLES / 'demo-v1.jsonl'), '\n'.join(logs.output))
        self.assertNotIn('private-error', '\n'.join(logs.output))

    def test_module_command_needs_no_credentials(self):
        """The actual command entry point imports and publishes without reading an environment file."""
        result = subprocess.run([sys.executable, '-m', 'decisionrag.cli', 'ingest', '--input',
            str(EXAMPLES / 'demo-v1.jsonl'), '--corpus-root', str(self.root), '--corpus-id', 'demo'],
            cwd=self.temp.name, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['document_count'], 2)


class SciFactCLITests(unittest.TestCase):
    """Dataset acquisition is explicit and does not load inference credentials."""

    def test_scifact_download_dispatches_without_loading_credentials_or_optional_models(self):
        output = io.StringIO()
        with patch('decisionrag.scifact.download_archive', return_value={'sha256': 'fixture'}) as download, \
             patch('decisionrag.config.load_api_key', side_effect=AssertionError('No credentials for downloads')), \
             redirect_stdout(output):
            status = main(['scifact', 'download', '--archive', '/tmp/scifact-fixture.zip'])
        self.assertEqual(status, 0)
        download.assert_called_once_with(Path('/tmp/scifact-fixture.zip'))
        self.assertEqual(json.loads(output.getvalue()), {'sha256': 'fixture'})

    def test_scifact_preparation_errors_identify_operator_paths_without_a_traceback(self):
        with patch('decisionrag.scifact.prepare', side_effect=ValueError('invalid fixture')), \
             self.assertLogs('decisionrag.scifact', level='ERROR') as logs:
            status = main(['scifact', 'prepare', '--archive', '/tmp/scifact.zip', '--model-path', '/tmp/e5',
                           '--output', '/tmp/new-m7-run', '--corpus-root', '/tmp/corpora'])
        self.assertEqual(status, 1)
        self.assertIn('/tmp/scifact.zip', logs.output[0])
        self.assertIn('/tmp/e5', logs.output[0])
        self.assertNotIn('invalid fixture', logs.output[0])
