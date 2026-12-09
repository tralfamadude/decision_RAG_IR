import asyncio
import io
import json
import logging
import os
import ssl
import tempfile
import unittest
from contextlib import AsyncExitStack
from dataclasses import asdict, replace
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx

from decisionrag.data import Node, Query
from decisionrag.ingest import import_jsonl
from decisionrag.judge import OpenRouterJudge
from decisionrag.retrieve import SearchPolicy, search
from decisionrag.service import ServiceSettings, UTCFormatter, create_app, load_settings, main
from decisionrag.store import open_corpus, publish_corpus


APP_KEY = 'application-test-key-' + 'x' * 32
UPSTREAM_KEY = 'upstream-test-key'


class ServiceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        docs = [dict(source_id='cards', title='Membership cards', source_locator='fixture://cards', passages=[
                    dict(source_id='gold', text='Exact replacement evidence.\n原文', source_locator='fixture://cards#gold', section_path=['Replacement']),
                    dict(source_id='hours', text='Office hours.', source_locator='fixture://cards#hours', section_path=[])]),
                dict(source_id='parking', title='Parking', source_locator='fixture://parking', passages=[
                    dict(source_id='lot', text='Visitor lot.', source_locator='fixture://parking#lot', section_path=[])])]
        prepared = import_jsonl(io.StringIO('\n'.join(json.dumps(doc) for doc in docs)))
        self.revision = publish_corpus(self.root, 'demo', prepared.nodes, documents=prepared.documents)
        self.policy = SearchPolicy((2,), 10000, 100, 20, max_concurrency=4)
        self.settings = ServiceSettings(corpus_root=self.root, policies={'demo': self.policy}, app_key=APP_KEY,
                                        openrouter_key=UPSTREAM_KEY, max_active_searches=4, max_upstream_requests=2,
                                        max_query_chars=1000, max_body_bytes=4096, search_timeout=2., shutdown_grace=.1,
                                        upstream_attempts=1, upstream_timeout=1.)
        self.calls = []
        self.stack = AsyncExitStack()
        self.addAsyncCleanup(self.stack.aclose)

    async def handle(self, request):
        self.calls.append(request)
        keys = json.loads(request.content)['questions']
        return httpx.Response(200, json={'id': 'provider-request', 'model': 'typesafe/jev-1.13-20260917',
            'provider': 'fixture', 'usage': {'input_tokens': 10, 'output_tokens': 1, 'cost': .0001},
            'answers': {key: {'type': 'noul', 'noul': .9 if key.endswith('gold') else .3} for key in keys}})

    async def open_app(self, settings=None, handler=None):
        app = create_app(settings or self.settings, transport=httpx.MockTransport(handler or self.handle))
        await self.stack.enter_async_context(app.router.lifespan_context(app))
        client = await self.stack.enter_async_context(httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url='http://test'))
        return app, client

    async def post(self, client, **changes):
        return await client.post('/v1/search', headers={'Authorization': 'Bearer ' + APP_KEY},
                                 json={'corpus_id': 'demo', 'query': 'Replace my membership card', 'top_k': 2, **changes})

    async def test_authentication_precedes_body_parsing_and_makes_no_model_calls(self):
        app, client = await self.open_app()
        for headers in ({}, {'Authorization': 'Bearer wrong'}, {'Authorization': 'Basic nope'}):
            with self.subTest(headers=headers):
                response = await client.post('/v1/search', headers=headers, content=b'not-json')
                self.assertEqual(response.status_code, 401)
                self.assertEqual(response.headers['www-authenticate'], 'Bearer')
                self.assertEqual(response.headers['cache-control'], 'no-store')
                self.assertEqual(response.json()['request_id'], response.headers['x-request-id'])
        self.assertEqual(self.calls, [])

    async def test_browser_page_and_assets_are_public_but_contain_no_credentials_or_corpus_data(self):
        """The browser shell is free to load and cannot expose operator secrets or private configuration."""
        _, client = await self.open_app()
        for path, content_type in (('/', 'text/html'), ('/assets/search.js', 'text/javascript'),
                                   ('/assets/styles.css', 'text/css')):
            with self.subTest(path=path):
                response = await client.get(path)
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.headers['content-type'].startswith(content_type))
                self.assertEqual(response.headers['cache-control'], 'no-store')
                self.assertEqual(response.headers['x-content-type-options'], 'nosniff')
                self.assertEqual(response.headers['referrer-policy'], 'no-referrer')
                self.assertEqual(response.headers['x-frame-options'], 'DENY')
                self.assertIn("frame-ancestors 'none'", response.headers['content-security-policy'])
                self.assertNotIn("'unsafe-inline'", response.headers['content-security-policy'])
                for private in (APP_KEY, UPSTREAM_KEY, str(self.root)):
                    self.assertNotIn(private, response.text)
        page = await client.get('/')
        self.assertIn('Application key', page.text)
        self.assertIn('type="password"', page.text)
        self.assertIn('may incur charges', page.text)
        self.assertEqual(self.calls, [])

    async def test_browser_corpus_list_requires_authentication_and_reveals_only_permitted_ids_and_query_limit(self):
        """Only authenticated callers can discover configured corpus IDs; discovery never probes the provider."""
        app, client = await self.open_app()
        for headers in ({}, {'Authorization': 'Bearer wrong'},
                        [('Authorization', 'Bearer ' + APP_KEY), ('Authorization', 'Bearer ' + APP_KEY)]):
            response = await client.get('/v1/corpora', headers=headers)
            self.assertEqual(response.status_code, 401)
            self.assertNotIn('demo', response.text)
        response = await client.get('/v1/corpora', headers={'Authorization': 'Bearer ' + APP_KEY})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'corpus_ids': ['demo'], 'max_query_chars': 1000})
        self.assertEqual(response.headers['cache-control'], 'no-store')
        self.assertEqual(self.calls, [])
        app.state.runtime.accepting = False
        response = await client.get('/v1/corpora', headers={'Authorization': 'Bearer ' + APP_KEY})
        self.assertEqual(response.status_code, 503)

    async def test_browser_asset_routes_do_not_expose_arbitrary_package_files(self):
        """The asset whitelist prevents traversal and source/configuration downloads."""
        _, client = await self.open_app()
        for path in ('/assets/service.py', '/assets/index.html', '/assets/%2e%2e%2fservice.py', '/.env'):
            response = await client.get(path)
            self.assertEqual(response.status_code, 404)
        self.assertEqual(self.calls, [])

    async def test_invalid_queries_and_policy_overrides_make_no_model_calls(self):
        app, client = await self.open_app()
        for changes in ({'query': ''}, {'query': '   '}, {'query': 1}, {'query': 'x' * 1001},
                        {'top_k': 0}, {'top_k': 21}, {'top_k': True}, {'top_k': '2'},
                        {'model': 'other'}, {'history': []}, {'max_calls': 1000}):
            with self.subTest(changes=changes):
                response = await self.post(client, **changes)
                self.assertEqual(response.status_code, 422)
        self.assertEqual((await self.post(client, corpus_id='../escape')).status_code, 403)
        self.assertEqual(self.calls, [])

    async def test_health_readiness_is_local_and_tracks_missing_active_corpus(self):
        app, client = await self.open_app()
        self.assertEqual((await client.get('/health/live')).status_code, 200)
        self.assertEqual((await client.get('/health/ready')).status_code, 200)
        (self.root / 'demo' / 'ACTIVE').unlink()
        with self.assertLogs('decisionrag.service', level='ERROR') as captured:
            self.assertEqual((await client.get('/health/ready')).status_code, 503)
        self.assertIn(str(self.root / 'demo' / 'ACTIVE'), '\n'.join(captured.output))
        self.assertEqual((await client.get('/health/live')).status_code, 200)
        response = await self.post(client)
        self.assertEqual(response.status_code, 503)
        self.assertNotIn(str(self.root), response.text)
        self.assertEqual(self.calls, [])

    async def test_invalid_manifest_shape_keeps_health_available_and_search_unready(self):
        manifest = self.root / 'demo' / 'revisions' / self.revision / 'manifest.json'
        manifest.write_text('[]')
        app, client = await self.open_app()
        self.assertEqual((await client.get('/health/live')).status_code, 200)
        self.assertEqual((await client.get('/health/ready')).status_code, 503)
        response = await self.post(client)
        self.assertEqual(response.status_code, 503)
        self.assertNotIn(str(self.root), response.text)
        self.assertEqual(self.calls, [])

    async def test_api_matches_direct_core_and_preserves_exact_source_metadata(self):
        app, client = await self.open_app()
        async with httpx.AsyncClient(transport=httpx.MockTransport(self.handle)) as upstream:
            with open_corpus(self.root, 'demo') as corpus:
                direct = await search(corpus, Query('direct', 'demo', 'Replace my membership card', 2),
                                      OpenRouterJudge(upstream, UPSTREAM_KEY, max_attempts=1), self.policy)
        response = await self.post(client)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers['cache-control'], 'no-store')
        result = response.json()
        self.assertEqual(result['corpus_revision'], self.revision)
        self.assertEqual([row['passage_id'] for row in result['results']], [row.node.source_id for row in direct.results])
        self.assertEqual([row['text'] for row in result['results']], [row.node.text for row in direct.results])
        gold = result['results'][0]
        self.assertEqual((gold['document_id'], gold['title'], gold['section_path'], gold['source_locator']),
                         ('cards', 'Membership cards', ['Replacement'], 'fixture://cards#gold'))
        self.assertEqual(set(gold), {'rank', 'document_id', 'passage_id', 'title', 'section_path', 'text', 'source_locator'})
        self.assertEqual(result['request_id'], response.headers['x-request-id'])
        self.assertTrue(all(request.headers['Authorization'] == 'Bearer ' + UPSTREAM_KEY for request in self.calls))

    async def test_empty_corpus_returns_success_without_inference(self):
        publish_corpus(self.root, 'empty', [])
        settings = replace(self.settings, policies={'empty': SearchPolicy((), 10000, 100, 10)})
        app, client = await self.open_app(settings)
        response = await self.post(client, corpus_id='empty')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['results'], [])
        self.assertEqual(self.calls, [])

    async def test_actual_chunked_body_size_is_bounded_even_with_a_false_content_length(self):
        app, client = await self.open_app()

        async def chunks():
            yield b'{"query":"'
            yield b'x' * 5000
            yield b'"}'

        response = await client.post('/v1/search', content=chunks(), headers={
            'Authorization': 'Bearer ' + APP_KEY, 'Content-Type': 'application/json', 'Content-Length': '1'})
        self.assertEqual(response.status_code, 413)
        self.assertEqual(self.calls, [])

    async def test_body_read_is_inside_search_deadline(self):
        app, client = await self.open_app(replace(self.settings, search_timeout=.03))

        async def chunks():
            yield b'{'
            await asyncio.Event().wait()

        response = await client.post('/v1/search', content=chunks(), headers={
            'Authorization': 'Bearer ' + APP_KEY, 'Content-Type': 'application/json'})
        self.assertEqual(response.status_code, 504)
        self.assertEqual(self.calls, [])

    async def test_admission_rejects_overload_then_releases_capacity(self):
        entered, release = asyncio.Event(), asyncio.Event()

        async def handle(request):
            entered.set()
            await release.wait()
            return await self.handle(request)

        app, client = await self.open_app(replace(self.settings, max_active_searches=1), handle)
        first = asyncio.create_task(self.post(client))
        await asyncio.wait_for(entered.wait(), 1)
        self.assertEqual((await self.post(client)).status_code, 429)
        release.set()
        self.assertEqual((await first).status_code, 200)
        self.assertEqual((await self.post(client)).status_code, 200)
        self.assertFalse(app.state.runtime.jobs)

    async def test_global_limit_covers_multiple_queries_and_within_query_batches(self):
        nodes = [Node(f'n{n}', None, 'passage', 'Evidence', n, text='x' * 1500, source_id=f'e{n}') for n in range(4)]
        publish_corpus(self.root, 'flat', nodes)
        policy = SearchPolicy((), 3000, 100, 20, max_concurrency=4)
        settings = replace(self.settings, policies={'flat': policy}, max_upstream_requests=2)
        entered, release = asyncio.Event(), asyncio.Event()
        active, peak, started = 0, 0, 0

        async def handle(request):
            nonlocal active, peak, started
            active += 1
            started += 1
            peak = max(peak, active)
            if active == 2:
                entered.set()
            try:
                await release.wait()
                return await self.handle(request)
            finally:
                active -= 1

        app, client = await self.open_app(settings, handle)
        requests = [asyncio.create_task(self.post(client, corpus_id='flat')) for _ in range(2)]
        await asyncio.wait_for(entered.wait(), 1)
        await asyncio.sleep(0)
        self.assertEqual(started, 2)
        release.set()
        responses = await asyncio.gather(*requests)
        self.assertTrue(all(response.status_code == 200 for response in responses))
        self.assertEqual(peak, 2)
        self.assertEqual(started, 8)
        self.assertEqual(active, 0)

    async def test_deadlines_cancel_upstream_and_queued_work_without_leaking_permits(self):
        active, cancelled = 0, 0
        blocking = True

        async def handle(request):
            nonlocal active, cancelled
            active += 1
            try:
                if blocking:
                    await asyncio.Event().wait()
                return await self.handle(request)
            except asyncio.CancelledError:
                cancelled += 1
                raise
            finally:
                active -= 1

        app, client = await self.open_app(replace(self.settings, max_upstream_requests=1, search_timeout=.04), handle)
        responses = await asyncio.gather(self.post(client), self.post(client))
        self.assertTrue(all(response.status_code == 504 for response in responses))
        self.assertGreater(cancelled, 0)
        self.assertEqual(active, 0)
        self.assertFalse(app.state.runtime.jobs)
        blocking = False
        self.assertEqual((await self.post(client)).status_code, 200)

    async def test_caller_task_cancellation_drains_upstream_and_releases_admission(self):
        entered, release, cancelled = asyncio.Event(), asyncio.Event(), asyncio.Event()

        async def handle(request):
            entered.set()
            try:
                await release.wait()
                return await self.handle(request)
            except asyncio.CancelledError:
                cancelled.set()
                raise

        app, client = await self.open_app(replace(self.settings, max_active_searches=1), handle)
        task = asyncio.create_task(self.post(client))
        await asyncio.wait_for(entered.wait(), 1)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertTrue(cancelled.is_set())
        self.assertFalse(app.state.runtime.jobs)
        release.set()
        self.assertEqual((await self.post(client)).status_code, 200)

    async def test_upstream_failures_are_explicit_and_sanitized(self):
        for status, body, expected in ((401, {'error': 'secret'}, 503), (429, {'error': 'secret'}, 503),
                                       (503, {'error': 'secret'}, 503), (200, {'answers': 'secret'}, 502)):
            async def handle(request):
                self.calls.append(request)
                return httpx.Response(status, json=body)

            app, client = await self.open_app(handler=handle)
            with self.subTest(status=status):
                response = await self.post(client)
                self.assertEqual(response.status_code, expected)
                self.assertIn('request_id', response.json())
                for secret in ('secret', APP_KEY, UPSTREAM_KEY, str(self.root)):
                    self.assertNotIn(secret, response.text)
                self.assertNotIn('results', response.json())

    async def test_local_request_fit_failure_is_not_mislabeled_as_a_provider_failure(self):
        settings = replace(self.settings, policies={'demo': replace(self.policy, max_request_bytes=1)})
        app, client = await self.open_app(settings)
        response = await self.post(client)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()['error']['code'], 'search_unavailable')
        self.assertNotIn('results', response.json())
        self.assertEqual(self.calls, [])

    async def test_transport_diagnostics_reach_operator_logs_without_query_or_credentials(self):
        error = ssl.SSLError(1, 'private-query ' + UPSTREAM_KEY)
        error.library, error.reason = 'SSL', 'SSLV3_ALERT_BAD_RECORD_MAC'

        async def handle(request):
            await request.extensions['trace']('http11.receive_response_headers.failed', {'exception': error})
            raise error

        app, client = await self.open_app(handler=handle)
        with self.assertLogs('decisionrag.service', level='ERROR') as captured:
            response = await self.post(client, query='private-query')
        self.assertEqual(response.status_code, 503)
        logs = '\n'.join(captured.output)
        self.assertIn('SSLV3_ALERT_BAD_RECORD_MAC', logs)
        self.assertIn('http11.receive_response_headers.failed', logs)
        self.assertIn(response.json()['request_id'], logs)
        for value in ('private-query', APP_KEY, UPSTREAM_KEY):
            self.assertNotIn(value, logs)

    async def test_search_recovers_from_raw_and_wrapped_bad_record_mac_with_three_attempts(self):
        """The service retries the actual failed upstream batch and returns a complete search result."""
        requests = []

        async def handle(request):
            requests.append(request)
            if len(requests) <= 2:
                error = ssl.SSLError(1, 'private transport message')
                error.library, error.reason = 'SSL', 'SSLV3_ALERT_BAD_RECORD_MAC'
                if len(requests) == 2:
                    raise httpx.ReadError('private transport message', request=request) from error
                raise error
            return await self.handle(request)

        app, client = await self.open_app(replace(self.settings, upstream_attempts=3), handle)
        with patch('decisionrag.judge.sleep', new_callable=AsyncMock) as sleep:
            response = await self.post(client)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['results'])
        self.assertEqual([call.args[0] for call in sleep.await_args_list], [.5, 1.])
        self.assertEqual(len({request.content for request in requests[:3]}), 1)
        self.assertFalse(app.state.runtime.jobs)

    async def test_retry_backoff_releases_the_global_upstream_permit(self):
        waiting, release = asyncio.Event(), asyncio.Event()
        failed = False

        async def backoff(delay):
            waiting.set()
            await release.wait()

        async def handle(request):
            nonlocal failed
            if json.loads(request.content)['state']['query'] == 'first' and not failed:
                failed = True
                return httpx.Response(503)
            return await self.handle(request)

        app, client = await self.open_app(replace(self.settings, max_upstream_requests=1, upstream_attempts=2), handle)
        with patch('decisionrag.judge.sleep', backoff):
            first = asyncio.create_task(self.post(client, query='first'))
            await asyncio.wait_for(waiting.wait(), 1)
            second = await asyncio.wait_for(self.post(client, query='second'), 1)
            self.assertEqual(second.status_code, 200)
            release.set()
            self.assertEqual((await first).status_code, 200)

    async def test_shutdown_finishes_work_within_grace_before_closing_client(self):
        entered, release = asyncio.Event(), asyncio.Event()

        async def handle(request):
            entered.set()
            await release.wait()
            return await self.handle(request)

        app = create_app(replace(self.settings, shutdown_grace=1.), transport=httpx.MockTransport(handle))
        lifetime = app.router.lifespan_context(app)
        await lifetime.__aenter__()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url='http://test') as client:
            task = asyncio.create_task(self.post(client))
            await asyncio.wait_for(entered.wait(), 1)
            closing = asyncio.create_task(lifetime.__aexit__(None, None, None))
            await asyncio.sleep(0)
            self.assertFalse(app.state.runtime.client.is_closed)
            self.assertEqual((await self.post(client)).status_code, 503)
            release.set()
            self.assertEqual((await task).status_code, 200)
            await closing
            self.assertTrue(app.state.runtime.client.is_closed)

    async def test_client_disconnect_cancels_actual_upstream_request(self):
        entered, cancelled = asyncio.Event(), asyncio.Event()

        async def handle(request):
            entered.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelled.set()
                raise

        app, client = await self.open_app(handler=handle)
        messages = asyncio.Queue()
        await messages.put({'type': 'http.request', 'body': json.dumps({
            'corpus_id': 'demo', 'query': 'Replace card', 'top_k': 2}).encode(), 'more_body': False})
        sent = []

        async def send(message):
            sent.append(message)

        scope = {'type': 'http', 'asgi': {'version': '3.0'}, 'http_version': '1.1', 'method': 'POST',
                 'scheme': 'http', 'path': '/v1/search', 'raw_path': b'/v1/search', 'query_string': b'',
                 'root_path': '', 'server': ('test', 80), 'client': ('test', 1234),
                 'headers': [(b'authorization', ('Bearer ' + APP_KEY).encode()), (b'content-type', b'application/json')]}
        task = asyncio.create_task(app(scope, messages.get, send))
        await asyncio.wait_for(entered.wait(), 1)
        await messages.put({'type': 'http.disconnect'})
        await asyncio.wait_for(task, 1)
        self.assertTrue(cancelled.is_set())
        self.assertFalse(app.state.runtime.jobs)

    async def test_shutdown_drains_then_cancels_work_and_closes_shared_client(self):
        entered, cancelled = asyncio.Event(), asyncio.Event()

        async def handle(request):
            entered.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelled.set()
                raise

        app = create_app(replace(self.settings, shutdown_grace=.01), transport=httpx.MockTransport(handle))
        lifetime = app.router.lifespan_context(app)
        await lifetime.__aenter__()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url='http://test') as client:
            task = asyncio.create_task(self.post(client))
            await asyncio.wait_for(entered.wait(), 1)
            shared = app.state.runtime.client
            await lifetime.__aexit__(None, None, None)
            self.assertEqual((await task).status_code, 503)
            self.assertTrue(cancelled.is_set())
            self.assertTrue(shared.is_closed)
            self.assertEqual((await self.post(client)).status_code, 503)
            self.assertEqual((await client.get('/health/ready')).status_code, 503)

    def test_service_settings_reject_invalid_limits_corpus_names_and_unsafe_credentials(self):
        cases = ({'app_key': 'short'}, {'app_key': ''}, {'app_key': ' ' * 40},
                 {'openrouter_key': APP_KEY}, {'max_active_searches': 0}, {'max_upstream_requests': True},
                 {'search_timeout': float('nan')}, {'shutdown_grace': -1}, {'upstream_timeout': 0},
                 {'policies': {}}, {'policies': {'../escape': self.policy}})
        for changes in cases:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                replace(self.settings, **changes)
        self.assertNotIn(APP_KEY, repr(self.settings))
        self.assertNotIn(UPSTREAM_KEY, repr(self.settings))

    def test_explicit_service_config_resolves_paths_and_environment_credentials_take_precedence(self):
        raw = asdict(self.settings)
        for key in ('app_key', 'openrouter_key'):
            raw.pop(key)
        raw['corpus_root'] = 'snapshots'
        config = self.root / 'service.json'
        config.write_text(json.dumps(raw))
        env = self.root / '.env'
        env.write_text('APP_API_KEY=' + 'f' * 32 + '\nOPENROUTER_API_KEY=file-key\n')
        with patch.dict(os.environ, {'APP_API_KEY': APP_KEY, 'OPENROUTER_API_KEY': UPSTREAM_KEY}, clear=True):
            result = load_settings(config, env)
            self.assertEqual(result.app_key, APP_KEY)
            self.assertEqual(result.openrouter_key, UPSTREAM_KEY)
            self.assertEqual(result.corpus_root, (self.root / 'snapshots').resolve())
            self.assertEqual(result.policies['demo'], self.policy)
            self.assertNotIn('file-key', repr(result))

    def test_cli_requires_config_and_runs_one_worker_without_loading_real_credentials(self):
        with patch('decisionrag.service.load_settings', return_value=self.settings) as load, patch('uvicorn.run') as run, \
                patch('decisionrag.service.logging.config.dictConfig'):
            self.assertEqual(main(['--config', 'fixture.json', '--env-file', 'fixture.env']), 0)
        load.assert_called_once_with(Path('fixture.json'), Path('fixture.env'))
        self.assertEqual(run.call_args.kwargs['workers'], 1)
        self.assertEqual(run.call_args.kwargs['port'], 9000)
        self.assertFalse(run.call_args.kwargs['access_log'])
        self.assertEqual(run.call_args.kwargs['timeout_graceful_shutdown'], self.settings.shutdown_grace)

    def test_log_timestamp_is_utc_iso_format(self):
        record = logging.LogRecord('test', logging.INFO, '', 0, 'message', (), None)
        stamp = UTCFormatter().formatTime(record)
        self.assertTrue(stamp.endswith('Z'))
        self.assertEqual(datetime.fromisoformat(stamp.replace('Z', '+00:00')).tzinfo, timezone.utc)


if __name__ == '__main__':
    unittest.main()
