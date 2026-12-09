"""Exercise the downloadable-corpus browser configuration through ASGI without a browser."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from decisionrag.scifact import construct_nodes
from decisionrag.service import create_app, load_settings
from decisionrag.store import publish_corpus


EXAMPLE = Path(__file__).resolve().parents[1] / 'service-config.scifact.example.json'


class SciFactBrowserConfigTests(unittest.IsolatedAsyncioTestCase):
    """The scientific demo uses ordinary authenticated discovery/search and exact abstracts."""

    async def test_example_config_discovers_scifact_and_returns_exact_source_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = json.loads(EXAMPLE.read_text())
            config['corpus_root'] = str(root / 'corpora')
            path = root / 'config.json'
            path.write_text(json.dumps(config))
            env = root / '.env'
            app_key = 'test-scifact-application-key-' + 'x' * 32
            env.write_text('APP_API_KEY=' + app_key + '\nOPENROUTER_API_KEY=test-provider-key\n')
            documents = {'a': {'title': 'Cell evidence', 'text': 'Exact first sentence.\nSecond sentence.'},
                         'b': {'title': 'Another study', 'text': 'Unrelated evidence.'}}
            nodes, sources = construct_nodes(documents, {'a': 0, 'b': 0}, {0: ['a', 'b']})
            revision = publish_corpus(root / 'corpora', 'scifact', nodes, documents=sources)
            with patch.dict(os.environ, {}, clear=True):
                settings = load_settings(path, env)
            def provider(request):
                body = json.loads(request.content)
                answers = {}
                for key, question in body['questions'].items():
                    if question['type'] == 'choice':
                        answers[key] = {'type': 'choice', 'probabilities': {'abstract:a': .9, 'abstract:b': .1}}
                    else:
                        answers[key] = {'type': 'noul', 'noul': .9}
                return httpx.Response(200, json={'model': 'typesafe/jev-1.13-20260917', 'answers': answers,
                    'usage': {'input_tokens': 10, 'output_tokens': 1, 'cost': 0}})
            app = create_app(settings, transport=httpx.MockTransport(provider))
            async with app.router.lifespan_context(app), \
                 httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url='http://test') as client:
                self.assertEqual((await client.get('/')).status_code, 200)
                headers = {'Authorization': 'Bearer ' + app_key}
                discovery = await client.get('/v1/corpora', headers=headers)
                self.assertEqual(discovery.json()['corpus_ids'], ['scifact'])
                result = await client.post('/v1/search', headers=headers,
                    json={'corpus_id': 'scifact', 'query': 'A scientific claim.', 'top_k': 2})
            self.assertEqual(result.status_code, 200)
            body = result.json()
            self.assertEqual(body['corpus_revision'], revision)
            self.assertEqual(body['results'][0]['passage_id'], 'a')
            self.assertEqual(body['results'][0]['text'], documents['a']['text'])
            self.assertEqual(body['results'][0]['source_locator'], 'scifact:abstract:a')
