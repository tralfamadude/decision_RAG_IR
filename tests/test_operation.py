"""Verify operator publication against the live ASGI search lifecycle without paid calls."""
import asyncio
import io
import json
import tempfile
import unittest
from contextlib import AsyncExitStack, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import httpx

from decisionrag.cli import main
from decisionrag.retrieve import SearchPolicy
from decisionrag.service import ServiceSettings, create_app


EXAMPLES = Path(__file__).resolve().parents[1] / 'examples'
APP_KEY = 'operation-test-application-key-' + 'x' * 32


class PublicationWhileServingTests(unittest.IsolatedAsyncioTestCase):
    """Readers keep one revision while independent operator updates activate atomically."""

    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / 'corpora'
        self.settings = ServiceSettings(corpus_root=self.root, policies={'demo': SearchPolicy((5,), 64000, 100, 20)},
            app_key=APP_KEY, openrouter_key='mock-upstream-key', max_active_searches=4,
            max_upstream_requests=4, max_query_chars=4000, max_body_bytes=20000,
            search_timeout=5., shutdown_grace=.1)
        self.entered, self.release = asyncio.Event(), asyncio.Event()

    def publish(self, name):
        """Exercise the real CLI publication path while ASGI requests remain in flight."""
        output = io.StringIO()
        with redirect_stdout(output):
            status = main(['ingest', '--input', str(EXAMPLES / name),
                           '--corpus-root', str(self.root), '--corpus-id', 'demo'])
        self.assertEqual(status, 0)
        return json.loads(output.getvalue())['revision_id']

    async def provider(self, request):
        """Use equal valid judgments so every source passage survives the fixture's budgets."""
        body = json.loads(request.content)
        if body['state']['query'] == 'hold':
            self.entered.set()
            await self.release.wait()
        return httpx.Response(200, json={'model': 'typesafe/jev-1.13-20260917',
            'usage': {'input_tokens': 10, 'output_tokens': 1, 'cost': 0},
            'answers': {key: {'type': 'noul', 'noul': .9} for key in body['questions']}})

    async def open_app(self, stack):
        """Start a fresh service lifecycle against the same persistent corpus root."""
        app = create_app(self.settings, transport=httpx.MockTransport(self.provider))
        await stack.enter_async_context(app.router.lifespan_context(app))
        client = await stack.enter_async_context(httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url='http://test'))
        return app, client

    async def query(self, client, query='current'):
        """Return a complete public response through the authenticated endpoint."""
        return await client.post('/v1/search', headers={'Authorization': 'Bearer ' + APP_KEY},
                                 json={'corpus_id': 'demo', 'query': query, 'top_k': 20})

    async def test_ingest_search_update_inflight_search_and_restart_preserve_revision_identity(self):
        """Update/delete visibility changes only for newly captured snapshots and survives restart."""
        first = self.publish('demo-v1.jsonl')
        async with AsyncExitStack() as stack:
            app, client = await self.open_app(stack)
            original = (await self.query(client)).json()
            self.assertEqual(original['corpus_revision'], first)
            self.assertEqual({row['passage_id'] for row in original['results']}, {'replacement', 'hours', 'parking-lot'})
            old = asyncio.create_task(self.query(client, 'hold'))
            try:
                await asyncio.wait_for(self.entered.wait(), 1)
                second = self.publish('demo-v2.jsonl')
                self.assertNotEqual(first, second)
                current = (await self.query(client)).json()
                self.assertEqual(current['corpus_revision'], second)
                self.assertEqual({row['passage_id'] for row in current['results']}, {'replacement', 'booking'})
                replacement = next(row for row in current['results'] if row['passage_id'] == 'replacement')
                self.assertEqual(replacement['text'], 'Use the online replacement form.\nBring your membership number.')
                self.assertEqual(replacement['source_locator'], 'example://membership#replacement')
                self.release.set()
                previous = (await asyncio.wait_for(old, 1)).json()
                self.assertEqual(previous['corpus_revision'], first)
                self.assertEqual(previous['results'], original['results'])
                self.assertFalse(app.state.runtime.jobs)
            finally:
                self.release.set()
                if not old.done():
                    old.cancel()
                await asyncio.gather(old, return_exceptions=True)
        self.assertTrue(app.state.runtime.client.is_closed)
        async with AsyncExitStack() as stack:
            _, restarted = await self.open_app(stack)
            response = await self.query(restarted)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()['corpus_revision'], second)
            self.assertEqual(response.json()['results'], current['results'])

    async def test_failed_activation_keeps_both_inflight_and_new_searches_usable(self):
        """An operator publication error cannot replace the last known good active snapshot."""
        first = self.publish('demo-v1.jsonl')
        async with AsyncExitStack() as stack:
            _, client = await self.open_app(stack)
            old = asyncio.create_task(self.query(client, 'hold'))
            try:
                await asyncio.wait_for(self.entered.wait(), 1)
                with patch('decisionrag.store.os.replace', side_effect=OSError('fixture activation failure')):
                    with self.assertLogs('decisionrag.cli', level='ERROR'), redirect_stdout(io.StringIO()):
                        status = main(['ingest', '--input', str(EXAMPLES / 'demo-v2.jsonl'),
                                       '--corpus-root', str(self.root), '--corpus-id', 'demo'])
                self.assertEqual(status, 1)
                self.assertEqual((await client.get('/health/ready')).status_code, 200)
                current = await self.query(client)
                self.release.set()
                previous = await asyncio.wait_for(old, 1)
                self.assertEqual(current.status_code, 200)
                self.assertEqual(previous.status_code, 200)
                self.assertEqual(current.json()['corpus_revision'], first)
                self.assertEqual(previous.json()['results'], current.json()['results'])
            finally:
                old.cancel()
                await asyncio.gather(old, return_exceptions=True)
