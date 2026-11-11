"""Single-process authenticated search service over immutable local corpus snapshots."""
import argparse
import asyncio
import hmac
import json
import logging
import logging.config
import math
import os
import re
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from importlib.resources import files
from pathlib import Path
from uuid import uuid4

import httpx
from dotenv import dotenv_values
from fastapi import FastAPI, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.requests import ClientDisconnect
from starlette.responses import JSONResponse, Response

from .config import load_api_key
from .data import Query
from .judge import InvalidJudgment, JudgeDeadlineExceeded, OpenRouterJudge
from .retrieve import RetrievalError, SearchPolicy, search
from .store import open_corpus


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ServiceSettings:
    """Operator-owned corpus permissions and limits; secrets never appear in repr."""

    corpus_root: Path
    policies: dict[str, SearchPolicy]
    app_key: str = field(repr=False)
    openrouter_key: str = field(repr=False)
    max_active_searches: int
    max_upstream_requests: int
    max_query_chars: int
    max_body_bytes: int
    search_timeout: float
    shutdown_grace: float
    upstream_attempts: int = 3
    upstream_timeout: float = 30.

    def __post_init__(self):
        """Reject unsafe credentials and invalid limits before creating a network client."""
        for name in ('app_key', 'openrouter_key'):
            value = getattr(self, name)
            if not isinstance(value, str) or not value or any(char.isspace() for char in value):
                raise ValueError(f'Set a nonempty {name} without whitespace')
        if len(self.app_key) < 32 or hmac.compare_digest(self.app_key.encode(), self.openrouter_key.encode()):
            raise ValueError('APP_API_KEY must have at least 32 characters and differ from OPENROUTER_API_KEY')
        if not isinstance(self.corpus_root, Path) or not self.policies:
            raise ValueError('Configure a corpus_root Path and at least one permitted corpus policy')
        if any(not isinstance(name, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,127}', name)
               or not isinstance(policy, SearchPolicy) for name, policy in self.policies.items()):
            raise ValueError('Configure valid permitted corpus IDs and SearchPolicy values')
        for name in ('max_active_searches', 'max_upstream_requests', 'max_query_chars', 'max_body_bytes', 'upstream_attempts'):
            value = getattr(self, name)
            if type(value) is not int or value < 1:
                raise ValueError(f'{name} must be a positive integer')
        for name in ('search_timeout', 'upstream_timeout', 'shutdown_grace'):
            value = getattr(self, name)
            if type(value) not in (int, float) or not math.isfinite(value) or value < 0 or value == 0 and name != 'shutdown_grace':
                raise ValueError(f'{name} must be finite and positive (shutdown_grace may be zero)')


class SearchInput(BaseModel):
    """Accept query data only; callers cannot override credentials or retrieval policy."""

    model_config = ConfigDict(strict=True, extra='forbid')
    corpus_id: str = Field(min_length=1)
    query: str = Field(min_length=1)
    top_k: int = Field(default=10, ge=1, le=20)


class LimitedClient:
    """Hold one global permit per complete HTTP attempt, releasing it during retry backoff."""

    def __init__(self, client, concurrency):
        self.client = client
        self.permits = asyncio.Semaphore(concurrency)

    async def post(self, *args, **kwargs):
        """HTTPX post reads the response body before releasing this attempt's permit."""
        async with self.permits:
            return await self.client.post(*args, **kwargs)


class Runtime:
    """Own admission, the shared HTTP client, and service-level operational counters."""

    def __init__(self, settings, client):
        self.settings, self.client = settings, client
        self.judge = OpenRouterJudge(LimitedClient(client, settings.max_upstream_requests), settings.openrouter_key,
                                    max_attempts=settings.upstream_attempts, request_timeout=settings.upstream_timeout,
                                    total_timeout=settings.search_timeout)
        self.accepting, self.jobs = True, set()
        self.counts = {'completed': 0, 'failed': 0, 'rejected': 0, 'cancelled': 0}
        self.last_error_log, self.suppressed_errors = float('-inf'), 0

    def error(self, message, *args):
        """Report actionable failures at most ten times per second, aggregating repeats."""
        now = asyncio.get_running_loop().time()
        if now - self.last_error_log < .1:
            self.suppressed_errors += 1
            return
        logger.error(message + '; suppressed_since_previous=%d', *args, self.suppressed_errors)
        self.last_error_log, self.suppressed_errors = now, 0

    def ready(self):
        """Probe only local validated snapshots; health checks never contact the provider."""
        if not self.accepting:
            return False
        for corpus_id in self.settings.policies:
            try:
                with open_corpus(self.settings.corpus_root, corpus_id):
                    pass
            except Exception as error:
                # A malformed snapshot can fail before the reader validates its manifest.
                self.error('Corpus unavailable at %s (%s); publish a validated snapshot and verify reader permissions',
                           getattr(error, 'filename', None) or self.settings.corpus_root / corpus_id, type(error).__name__)
                return False
        return True


def failure(status, code, message, request_id):
    """Return stable caller-safe errors with a server-generated correlation ID."""
    headers = {'X-Request-ID': request_id, 'Cache-Control': 'no-store'}
    if status == 401:
        headers['WWW-Authenticate'] = 'Bearer'
    if status == 429:
        headers['Retry-After'] = '1'
    return JSONResponse({'request_id': request_id, 'error': {'code': code, 'message': message}},
                        status_code=status, headers=headers)


async def disconnect(request):
    """Listen after the body is consumed, so only one task reads the ASGI receive channel."""
    while (await request.receive())['type'] != 'http.disconnect':
        pass


async def execute(request, runtime, request_id, deadline):
    """Bound body ingestion, provider waits/retries, retrieval, and disconnect cleanup together."""
    settings = runtime.settings
    try:
        async with asyncio.timeout_at(deadline):
            if request.headers.get('content-type', '').split(';')[0].strip().lower() != 'application/json':
                return failure(415, 'unsupported_media_type', 'Use application/json.', request_id)
            chunks, size = [], 0
            async for chunk in request.stream():
                size += len(chunk)
                if size > settings.max_body_bytes:
                    return failure(413, 'request_too_large', 'Search request exceeds the body limit.', request_id)
                chunks.append(chunk)
            try:
                query = SearchInput.model_validate_json(b''.join(chunks))
            except ValidationError:
                return failure(422, 'invalid_request', 'Provide corpus_id, a nonempty query, and top_k between 1 and 20.', request_id)
            if not query.query.strip() or len(query.query) > settings.max_query_chars:
                return failure(422, 'invalid_query', 'Query is blank or exceeds the configured length limit.', request_id)
            if query.corpus_id not in settings.policies:
                return failure(403, 'corpus_forbidden', 'This corpus is not permitted.', request_id)
            try:
                corpus = open_corpus(settings.corpus_root, query.corpus_id)
            except Exception as error:
                runtime.error('Search %s: corpus unavailable at %s (%s); publish a validated snapshot and verify permissions',
                              request_id, getattr(error, 'filename', None) or settings.corpus_root / query.corpus_id, type(error).__name__)
                return failure(503, 'corpus_unavailable', 'The search corpus is unavailable.', request_id)
            with corpus:
                if asyncio.get_running_loop().time() >= deadline:
                    raise TimeoutError
                retrieval = asyncio.create_task(search(corpus, Query(request_id, query.corpus_id, query.query, query.top_k),
                                                        runtime.judge, settings.policies[query.corpus_id]))
                watcher = asyncio.create_task(disconnect(request))
                try:
                    done, _ = await asyncio.wait((retrieval, watcher), return_when=asyncio.FIRST_COMPLETED)
                    if retrieval not in done:
                        runtime.counts['cancelled'] += 1
                        return failure(499, 'client_disconnected', 'The caller disconnected.', request_id)
                    result = retrieval.result()
                finally:
                    for task in (retrieval, watcher):
                        if not task.done():
                            task.cancel()
                    await asyncio.gather(retrieval, watcher, return_exceptions=True)
                if asyncio.get_running_loop().time() >= deadline:
                    raise TimeoutError
                runtime.counts['completed'] += 1
                return JSONResponse({'request_id': request_id, 'corpus_id': result.corpus_id,
                    'corpus_revision': result.corpus_revision, 'results': [
                        {'rank': row.rank, 'document_id': row.node.document_id, 'passage_id': row.node.source_id,
                         'title': row.document.title if row.document else None, 'section_path': list(row.node.section_path),
                         'text': row.node.text, 'source_locator': row.node.source_locator} for row in result.results]},
                    headers={'X-Request-ID': request_id, 'Cache-Control': 'no-store'})
    except ClientDisconnect:
        runtime.counts['cancelled'] += 1
        return failure(499, 'client_disconnected', 'The caller disconnected.', request_id)
    except TimeoutError:
        runtime.counts['failed'] += 1
        return failure(504, 'deadline_exceeded', 'Search deadline exceeded.', request_id)
    except RetrievalError as error:
        runtime.counts['failed'] += 1
        cause = error.__cause__
        if isinstance(cause, JudgeDeadlineExceeded):
            return failure(504, 'deadline_exceeded', 'Search deadline exceeded.', request_id)
        status = 502 if isinstance(cause, InvalidJudgment) else 503
        diagnostics = [{'outcome': attempt.outcome, 'status': attempt.status_code,
                        'transport_errors': [asdict(detail) for detail in attempt.transport_errors],
                        'failed_phases': [name for name in attempt.transport_events if name.endswith('.failed')]}
                       for attempt in getattr(cause, 'attempts', ())]
        runtime.error('Search %s: %s attempts=%s; verify provider credentials/credits, Decisions contract, model availability, and corpus budgets',
                      request_id, type(cause or error).__name__, json.dumps(diagnostics))
        code = 'upstream_failure' if cause is not None else 'search_unavailable'
        return failure(status, code, 'Search could not complete. Try again later.', request_id)
    except Exception as error:
        runtime.counts['failed'] += 1
        runtime.error('Search %s: unexpected %s; inspect service configuration and application code', request_id, type(error).__name__)
        return failure(500, 'internal_error', 'Search could not complete.', request_id)


def create_app(settings: ServiceSettings, *, transport=None):
    """Create one process-owned client and admission pool; inject a transport for offline tests."""
    @asynccontextmanager
    async def lifespan(app):
        """Stop admissions, drain within grace, cancel remaining work, then close the client."""
        client = httpx.AsyncClient(transport=transport, limits=httpx.Limits(
            max_connections=settings.max_upstream_requests, max_keepalive_connections=settings.max_upstream_requests))
        runtime = Runtime(settings, client)
        app.state.runtime = runtime
        logger.info('Search service starting; local_ready=%s', runtime.ready())
        try:
            yield
        finally:
            runtime.accepting = False
            if runtime.jobs:
                _, pending = await asyncio.wait(tuple(runtime.jobs), timeout=settings.shutdown_grace)
                for task in pending:
                    task.cancel()
                await asyncio.gather(*tuple(runtime.jobs), return_exceptions=True)
            await client.aclose()
            logger.info('Search service stopped; counts=%s suppressed_errors=%d', runtime.counts, runtime.suppressed_errors)

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    browser_headers = {'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff',
        'Referrer-Policy': 'no-referrer', 'X-Frame-Options': 'DENY',
        'Content-Security-Policy': "default-src 'none'; script-src 'self'; style-src 'self'; "
                                 "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"}
    browser_files = {name: files('decisionrag').joinpath('web', name).read_text(encoding='utf-8')
                     for name in ('index.html', 'search.js', 'styles.css')}

    def access_error(request, request_id):
        """Apply the same authentication and lifecycle boundary to search and corpus discovery."""
        credentials = request.headers.getlist('authorization')
        parts = credentials[0].split() if len(credentials) == 1 else []
        if len(parts) != 2 or parts[0].lower() != 'bearer' or not hmac.compare_digest(parts[1].encode(), settings.app_key.encode()):
            return failure(401, 'unauthorized', 'A valid application credential is required.', request_id)
        runtime = getattr(app.state, 'runtime', None)
        if runtime is None or not runtime.accepting:
            return failure(503, 'service_unavailable', 'The search service is unavailable.', request_id)
        return None

    @app.get('/')
    async def browser():
        """Serve a secret-free search shell; configured corpus IDs require authentication."""
        return Response(browser_files['index.html'], media_type='text/html', headers=browser_headers)

    @app.get('/assets/{name}')
    async def browser_asset(name: str):
        """Serve only the two packaged browser assets, without accepting filesystem paths."""
        media = {'search.js': 'text/javascript', 'styles.css': 'text/css'}
        if name not in media:
            return Response(status_code=404, headers=browser_headers)
        return Response(browser_files[name], media_type=media[name], headers=browser_headers)

    @app.get('/v1/corpora')
    async def corpora(request: Request):
        """List permitted identifiers and the query limit without loading corpora or contacting the provider."""
        error = access_error(request, uuid4().hex)
        if error is not None:
            return error
        return JSONResponse({'corpus_ids': sorted(settings.policies), 'max_query_chars': settings.max_query_chars},
                            headers={'Cache-Control': 'no-store'})

    @app.get('/health/live')
    async def live():
        """Report process liveness without configuration or provider disclosures."""
        return {'status': 'live'}

    @app.get('/health/ready')
    async def ready():
        """Expose local readiness only; provider reachability is monitored separately."""
        runtime = getattr(app.state, 'runtime', None)
        available = runtime is not None and runtime.ready()
        return JSONResponse({'status': 'ready' if available else 'not_ready'}, status_code=200 if available else 503)

    @app.post('/v1/search')
    async def handle(request: Request):
        """Authenticate before parsing and reject overload before allocating retrieval work."""
        request_id = uuid4().hex
        error = access_error(request, request_id)
        if error is not None:
            return error
        runtime = app.state.runtime
        if len(runtime.jobs) >= settings.max_active_searches:
            runtime.counts['rejected'] += 1
            return failure(429, 'overloaded', 'Too many searches are in progress. Retry later.', request_id)
        deadline = asyncio.get_running_loop().time() + settings.search_timeout
        task = asyncio.create_task(execute(request, runtime, request_id, deadline))
        runtime.jobs.add(task)
        try:
            return await task
        except asyncio.CancelledError:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            if not runtime.accepting and not asyncio.current_task().cancelling():
                return failure(503, 'service_stopping', 'The search service is stopping.', request_id)
            runtime.counts['cancelled'] += 1
            raise
        finally:
            runtime.jobs.discard(task)

    return app


def load_settings(config_path: Path, env_file: Path = Path('.env')):
    """Read explicit operator JSON and two separate credentials without changing the environment."""
    raw = json.loads(config_path.read_text(encoding='utf-8'))
    root = Path(raw.pop('corpus_root'))
    policies = {name: SearchPolicy(**{**policy, 'branch_budgets': tuple(policy['branch_budgets'])})
                for name, policy in raw.pop('policies').items()}
    app_key = os.environ.get('APP_API_KEY')
    if app_key is None:
        app_key = dotenv_values(env_file, interpolate=False).get('APP_API_KEY')
    if not app_key:
        raise ValueError(f'Set APP_API_KEY in the environment or {env_file}; generate a separate random application credential')
    return ServiceSettings(corpus_root=(config_path.resolve().parent / root).resolve(), policies=policies,
                           app_key=app_key, openrouter_key=load_api_key(env_file), **raw)


class UTCFormatter(logging.Formatter):
    """Use UTC ISO timestamps for application and server operational logs."""

    def formatTime(self, record, datefmt=None):
        return datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')


def main(argv=None):
    """Run one ASGI process behind the operator's HTTPS proxy with explicit local settings."""
    import uvicorn
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--env-file', type=Path, default=Path('.env'))
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8000)
    args = parser.parse_args(argv)
    log_config = {'version': 1, 'disable_existing_loggers': False,
                  'formatters': {'utc': {'()': UTCFormatter, 'format': '%(asctime)s %(levelname)s %(name)s %(message)s'}},
                  'handlers': {'default': {'class': 'logging.StreamHandler', 'formatter': 'utc', 'stream': 'ext://sys.stderr'}},
                  'root': {'level': 'INFO', 'handlers': ['default']},
                  'loggers': {'uvicorn': {'handlers': ['default'], 'level': 'INFO', 'propagate': False},
                              'httpx': {'level': 'WARNING'}, 'httpcore': {'level': 'WARNING'}}}
    logging.config.dictConfig(log_config)
    try:
        settings = load_settings(args.config, args.env_file)
    except (OSError, ValueError, TypeError, KeyError) as error:
        logger.error('Cannot start with configuration %s (%s); check required fields, limits, APP_API_KEY, and OPENROUTER_API_KEY',
                     args.config, type(error).__name__)
        return 1
    uvicorn.run(create_app(settings), host=args.host, port=args.port, workers=1, access_log=False,
                timeout_graceful_shutdown=settings.shutdown_grace, log_config=log_config)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
