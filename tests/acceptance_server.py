"""Test-image-only server harness: real Uvicorn/HTTP with an injected offline provider."""
import argparse
import asyncio
import json
from pathlib import Path

import httpx
import uvicorn

from decisionrag.service import create_app, load_settings


def main():
    """Coordinate a held upstream batch through test-owned files, never a production option."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--port', type=int, required=True)
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--hold-directory', type=Path, required=True)
    args = parser.parse_args()
    settings = load_settings(args.config, args.hold_directory / 'absent.env')

    async def provider(request):
        """Return equal valid judgments after any requested test synchronization barrier."""
        body = json.loads(request.content)
        if body['state']['query'] == 'hold':
            (args.hold_directory / 'entered').touch()
            while not (args.hold_directory / 'release').exists():
                await asyncio.sleep(.02)
        return httpx.Response(200, json={'model': 'typesafe/jev-1.13-20260917',
            'usage': {'input_tokens': 10, 'output_tokens': 1, 'cost': 0},
            'answers': {key: {'type': 'noul', 'noul': .9} for key in body['questions']}})

    uvicorn.run(create_app(settings, transport=httpx.MockTransport(provider)), host=args.host,
                port=args.port, workers=1, access_log=False, timeout_graceful_shutdown=settings.shutdown_grace)


if __name__ == '__main__':
    main()
