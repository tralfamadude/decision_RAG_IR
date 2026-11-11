"""Opt-in real-process/socket acceptance checks for the Linux application test image."""
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx


EXAMPLES = Path(__file__).resolve().parents[1] / 'examples'
APP_KEY = 'container-acceptance-application-' + 'x' * 32


@unittest.skipUnless(os.environ.get('DECISIONRAG_CONTAINER_TESTS') == '1',
                     'real socket/process acceptance runs in the opt-in Linux test container')
class ContainerAcceptanceTests(unittest.TestCase):
    """Exercise installed commands, real HTTP, and restart persistence without external networking."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.root = self.directory / 'corpora'
        self.config = self.directory / 'service-config.json'
        settings = json.loads((EXAMPLES.parent / 'service-config.example.json').read_text())
        settings.update(search_timeout=10., shutdown_grace=1.)
        self.config.write_text(json.dumps(settings), encoding='utf-8')
        self.environment = {**os.environ, 'APP_API_KEY': APP_KEY, 'OPENROUTER_API_KEY': 'mock-upstream-key'}

    def publish(self, filename):
        """Run the installed operator CLI in a process outside any source checkout."""
        result = subprocess.run([sys.executable, '-m', 'decisionrag.cli', 'ingest', '--input', str(filename),
            '--corpus-root', str(self.root), '--corpus-id', 'demo'], cwd=self.directory,
            capture_output=True, text=True, timeout=10)
        return result

    def start(self, mock_provider):
        """Start an actual Uvicorn child and wait for local readiness with a finite timeout."""
        with socket.socket() as reservation:
            reservation.bind(('127.0.0.1', 0))
            port = reservation.getsockname()[1]
        if mock_provider:
            command = [sys.executable, str(Path(__file__).with_name('acceptance_server.py')),
                       '--config', str(self.config), '--port', str(port), '--hold-directory', str(self.directory)]
        else:
            command = [sys.executable, '-m', 'decisionrag.service', '--config', str(self.config),
                       '--env-file', str(self.directory / 'absent.env'), '--port', str(port)]
        log = (self.directory / f'server-{port}.log').open('w+', encoding='utf-8')
        process = subprocess.Popen(command, cwd=self.directory, env=self.environment,
                                   stdout=log, stderr=subprocess.STDOUT)
        process.log_path = Path(log.name)
        self.addCleanup(log.close)
        self.addCleanup(self.stop, process)
        base = f'http://127.0.0.1:{port}'
        until = time.monotonic() + 10
        while time.monotonic() < until and process.poll() is None:
            try:
                if httpx.get(base + '/health/ready', timeout=.2, trust_env=False).status_code == 200:
                    return process, base
            except httpx.TransportError:
                pass
            time.sleep(.02)
        log.flush()
        self.fail('Server failed to become ready: ' + Path(log.name).read_text())

    @staticmethod
    def stop(process):
        """Terminate only this test's child, allowing the service to close resources first."""
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)

    def query(self, base, query='current'):
        """Send a real authenticated HTTP search to the test-owned listener."""
        response = httpx.post(base + '/v1/search', headers={'Authorization': 'Bearer ' + APP_KEY},
            json={'corpus_id': 'demo', 'query': query, 'top_k': 20}, timeout=10, trust_env=False)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_installed_production_entrypoint_starts_without_a_provider_probe(self):
        """The production CLI runs as non-root and authenticates before any paid inference."""
        self.assertNotEqual(os.geteuid(), 0)
        self.assertEqual(self.publish(EXAMPLES / 'demo-v1.jsonl').returncode, 0)
        process, base = self.start(mock_provider=False)
        self.assertEqual(httpx.get(base + '/health/live', trust_env=False).json(), {'status': 'live'})
        page = httpx.get(base + '/', trust_env=False)
        self.assertEqual(page.status_code, 200)
        self.assertIn('Application key', page.text)
        for asset in ('search.js', 'styles.css'):
            self.assertEqual(httpx.get(base + '/assets/' + asset, trust_env=False).status_code, 200)
        response = httpx.post(base + '/v1/search', json={'corpus_id': 'demo', 'query': 'cards'}, trust_env=False)
        self.assertEqual(response.status_code, 401)
        self.stop(process)
        self.assertIn(process.returncode, (0, -signal.SIGTERM))
        self.assertIn('Application shutdown complete', process.log_path.read_text())

    def test_ingest_update_inflight_failure_and_process_restart_with_exact_sources(self):
        """A real server retains old readers, sees new snapshots, and reopens the active revision after restart."""
        receipt = self.publish(EXAMPLES / 'demo-v1.jsonl')
        self.assertEqual(receipt.returncode, 0, receipt.stderr)
        first = json.loads(receipt.stdout)['revision_id']
        process, base = self.start(mock_provider=True)
        original = self.query(base)
        self.assertEqual(original['corpus_revision'], first)
        self.assertEqual({row['passage_id'] for row in original['results']}, {'replacement', 'hours', 'parking-lot'})
        with ThreadPoolExecutor(max_workers=1) as workers:
            held = workers.submit(self.query, base, 'hold')
            try:
                until = time.monotonic() + 3
                while not (self.directory / 'entered').exists() and time.monotonic() < until:
                    time.sleep(.01)
                self.assertTrue((self.directory / 'entered').exists())
                receipt = self.publish(EXAMPLES / 'demo-v2.jsonl')
                self.assertEqual(receipt.returncode, 0, receipt.stderr)
                second = json.loads(receipt.stdout)['revision_id']
                current = self.query(base)
                self.assertNotEqual(first, second)
                self.assertEqual(current['corpus_revision'], second)
                self.assertEqual({row['passage_id'] for row in current['results']}, {'replacement', 'booking'})
                replacement = next(row for row in current['results'] if row['passage_id'] == 'replacement')
                self.assertEqual(replacement['text'], 'Use the online replacement form.\nBring your membership number.')
                self.assertEqual(replacement['source_locator'], 'example://membership#replacement')
                invalid = self.directory / 'invalid.jsonl'
                invalid.write_text('{"source_id":"incomplete"}\n', encoding='utf-8')
                failed = self.publish(invalid)
                self.assertEqual(failed.returncode, 1)
                self.assertEqual(self.query(base)['corpus_revision'], second)
            finally:
                (self.directory / 'release').touch()
            old = held.result(timeout=5)
            self.assertEqual(old['corpus_revision'], first)
            self.assertEqual(old['results'], original['results'])
        self.stop(process)
        self.assertIn(process.returncode, (0, -signal.SIGTERM))
        self.assertIn('Application shutdown complete', process.log_path.read_text())
        restarted, base = self.start(mock_provider=True)
        restored = self.query(base)
        self.assertEqual(restored['corpus_revision'], second)
        self.assertEqual(restored['results'], current['results'])
        self.stop(restarted)
        self.assertIn(restarted.returncode, (0, -signal.SIGTERM))
        self.assertIn('Application shutdown complete', restarted.log_path.read_text())
