# Operations

Status: M1 implemented, revised 2026-11-05. The data/import, SQLite snapshot, and metric modules run from the source checkout with Python 3.12 and no third-party runtime dependencies. The target remains an MIT-licensed server-side search engine using Jev through OpenRouter, serving one trusted application over a shared corpus in Docker on one Linux server. Provider integration, retrieval, the HTTP service, operator CLI, and Docker packaging remain planned; their procedures below are deployment guidance rather than working commands.

## Development environment

Use the conda environment `decision_RAG_IR` for every host Python command. The obsolete environment was renamed with Conda and its old directory removed at the user's request. The tested interpreter is Python 3.12.16. Activate this environment before running Python or package installation; do not install packages in base.

Initial host setup, run from a terminal authorized to manage the conda installation and safe-chain certificate directory:

```bash
conda create -n decision_RAG_IR python=3.12.16 -y
conda activate decision_RAG_IR
aikido-python --version
```

Only run `conda create` if the environment is absent. From the repository root, activate the environment and run `aikido-python -m unittest discover -s tests -v`. All 23 standard-library tests pass; the initial red run failed because the package did not yet exist. No dependency installation is required for M1.

Safe Chain requires a local proxy listener. This workspace's sandbox denies that listener with `listen EPERM` on `127.0.0.1`; the tests succeed through the normal approved escalation mechanism. A wrapper permission failure is an environment failure, not a red test result. Keep using the wrapper; do not disable its checks to work around sandbox permissions.

Use the installed safe-chain wrappers for supported package and Python commands, including ad hoc commands and future containers. `safe-chain --help` confirms that this installation configures wrappers; it is not a generic `safe-chain <arbitrary command>` runner. Verify the active wrappers after conda activation. Record exact package versions and model revisions in the implementation's lock/manifest files.

Write UTF-8 files with LF line endings. Keep code changes unstaged and uncommitted until explicitly requested.

## Data preparation

Download the selected upstream dataset archives with HTTPS; record their source revision, retrieval date, checksum, and attribution. Inspect source preprocessing scripts before porting only the required data logic. Do not run an archived project's environment installation as part of loading its data.

Artifact directories are `data/raw/`, `corpora/<corpus_id>/revisions/<revision_id>/`, and `runs/<run_id>/`. Each published revision contains `corpus.sqlite3` and `manifest.json`; `corpora/<corpus_id>/ACTIVE` names the selected revision. These local data directories are ignored by Git. Preserve original archives and evidence IDs. Validate all benchmark relevance-label IDs against the prepared corpus before spending on inference.

The normalized JSONL import contract is one document object per line, encoded as UTF-8. Required fields are `source_id`, `title`, `source_locator`, and a nonempty ordered `passages` list. Each passage requires `source_id`, exact `text`, `source_locator`, and a `section_path` list of strings (which may be empty). Document IDs and evidence IDs must each be unique within the corpus. Identical text under different evidence IDs stays distinct. Blank lines are ignored; an empty file creates an empty corpus. Source locators are stored as metadata and are never fetched.

```json
{"source_id":"membership","title":"Membership cards","source_locator":"fixture://membership","passages":[{"source_id":"replacement","text":"Request a replacement at the membership desk.","source_locator":"fixture://membership#replacement","section_path":["Replacement"]}]}
```

The importer creates document → passage nodes. Dataset adapters can add category levels using the same parent-linked `Node` records. Current validation requires uniform leaf depth, unique IDs, connected acyclic trees, nonempty evidence, and resolvable document provenance. Import and publication retain full text; provider request-fit checks and corpus-specific size limits are still pending with M2/M3. Do not interpret a validated M1 snapshot as proof that every passage fits the model.

The following source-checkout example runs without inference and uses an automatically removed temporary corpus:

```bash
conda activate decision_RAG_IR
aikido-python - <<'PY'
import io
from pathlib import Path
from tempfile import TemporaryDirectory
from decisionrag.ingest import NORMALIZATION_VERSION, import_jsonl
from decisionrag.store import open_corpus, publish_corpus

source = io.StringIO('{"source_id":"membership","title":"Membership cards","source_locator":"fixture://membership","passages":[{"source_id":"replacement","text":"Request a replacement at the membership desk.","source_locator":"fixture://membership#replacement","section_path":["Replacement"]}]}\n')
prepared = import_jsonl(source)
with TemporaryDirectory() as directory:
    root = Path(directory)
    revision = publish_corpus(
        root, "demo", prepared.nodes, documents=prepared.documents,
        source_manifest={"source": "synthetic operations example"},
        build_config={"normalization_version": NORMALIZATION_VERSION},
    )
    with open_corpus(root, "demo") as corpus:
        assert corpus.revision == revision
        assert corpus.get_node("passage:replacement").source_id == "replacement"
PY
```

For an actual import, open the input path with `encoding="utf-8"`, pass the stream to `import_jsonl`, and use the persistent corpus root with `publish_corpus`. Record dataset revision/checksums in `source_manifest` and normalization/build settings in `build_config`. Manifests record schema and revision identity, counts, validation status, and deterministic hierarchy/config hashes. The hashes identify build inputs; they are not signatures against an operator altering stored files.

`validate_qrels(labels, prepared.nodes)` checks evidence references separately from queries and storage. `retrieval_metrics(ranking, qrels, k=...)` computes Recall, Hit, and linear-gain nDCG. Duplicate ranked IDs earn gain once and still consume rank positions. A query with no positive qrels returns `None`; an empty ranking with positive qrels returns zeros. Aggregate failure denominators and benchmark reports belong to the later evaluation runner.

## Server deployment

The confirmed deployment target is a Docker container on one Linux server, serving one trusted application and one shared corpus. The proposed implementation uses one asynchronous FastAPI/ASGI process, a persistent local volume for corpus revisions, HTTPS at a trusted reverse proxy, and separately supplied application and OpenRouter credentials. The eventual corpus and its capacity/freshness requirements are unknown; operator-run complete-snapshot builds remain the initial update proposal.

Run as a non-root user. Give the query process read-only access to published corpus data; the operator's ingestion process owns writes. Keep secrets outside the image and repository. Use safe-chain for supported dependency commands in the build and development environments, pin versions, and check the built image before deployment. Do not enable multiple worker processes or replicas until the upstream quota has a coordinated or partitioned budget.

Configure corpus identifiers, active search policy, result/query limits, maximum admitted searches, per-query and process-wide upstream concurrency, deadlines, and bounded retries. The API caller cannot override internal model or navigation policy. Numeric capacity settings must come from measurements and account quotas.

Startup opens the shared HTTP client and checks credentials are configured, schema compatibility, and the active corpus. Readiness checks use local state and do not call a paid model. Monitor upstream success separately. Shutdown stops admissions, drains within a deadline, cancels remaining work, and closes clients/readers. An OpenRouter outage must produce clear request failures, not silently empty search results.

## Publishing and maintaining a corpus

1. Import a complete normalized document snapshot with stable IDs and source locators, using a single publisher.
2. Build a new hierarchy/database under a new revision directory while the existing revision remains available.
3. Complete transactions, close the database, validate it, and durably write its manifest. Preserve the current active revision on any failure.
4. Atomically replace only the small `ACTIVE` file on the same filesystem. Never overwrite a database used by current queries.
5. Verify that new searches report the new revision and resolve passages to its source data. Already admitted searches finish against their captured revision within the request deadline.

Edits and deletions are applied through the next complete snapshot in the proposed first version. Revisit this workflow if updates must become visible within minutes. Roll back only through an explicit operator action to a retained validated revision, considering that rollback can restore deleted content. Keep revisions needed by active requests. Retention cleanup is operator-controlled and must not delete an active/in-use revision.

Back up closed published databases together with their manifests and active-revision metadata; test restoration and schema compatibility before depending on a backup. A server restart must reopen the same active revision. The initial plan uses a local filesystem, not a shared network database file.

M1 publication supports one operator/publisher at a time. It validates before activation, closes and flushes SQLite, writes and flushes the manifest, and atomically replaces only `ACTIVE`. Readers open SQLite in read-only mode and keep their captured revision across later publication. A failed build or activation may leave an unreferenced revision for inspection; cleanup is manual and must preserve active/in-use revisions. A directory-sync error after replacing `ACTIVE` leaves durability uncertain: inspect `ACTIVE` before retrying. Do not edit published database or manifest files in place.

The source PDF now exists locally as `2610.35868v1.pdf`, supplied after the earlier host download failure. The versioned upstream link is in [research references](docs/references/README.md).

Relevant OWASP risks for M1 are injection and broken access control: SQL statements bind record values, corpus IDs cannot select arbitrary paths, and query readers cannot write through their connections. The corpus root must remain operator-owned. HTTP authentication, upstream credentials, request limits, and production logging are still later service work; M1 is not a network service.

## OpenRouter

Read `OPENROUTER_API_KEY` from the environment; never put its value in project files, request traces, or shell history. The adapter targets `https://openrouter.ai/api/alpha/decisions` with requested model `typesafe/jev-1.13`. Record the returned model/provider and response ID for every request. No credentials were inspected for this design.

Before the first benchmark run, verify the synthetic live contract, effective context limits, quota, and cost reporting. Choose a total run budget from the observed smoke-test costs. Recheck model availability and prices when starting a later run. Do not silently substitute a model or route to a different service.

On authentication or credit errors, stop and report the corrective action. Back off for rate limits and transient service failures within a bounded attempt/deadline budget. Treat missing or malformed judgments as failures. A failed query must not update conversational retrieval state or disappear from the benchmark report.

## Testing and benchmark runs

Develop with red/green TDD. Unit and fixture tests use an injected fake judge or mocked HTTP and consume no API credits. Mark live contract and benchmark tests separately; normal tests must not call OpenRouter.

Run data validation, then the small development smoke test, then freeze configuration before evaluating held-out queries. Store manifests, ranked evidence, protected stage traces, metrics, failures, and measured usage. Retain selected query IDs and checksums so a run can be audited without guessing which sample was used. Full benchmark reproduction is optional; the initial experiment checks architecture before proceeding to the service.

Run queries sequentially for latency measurement, with bounded concurrency within each query. Include waits and retries; exclude corpus loading from retrieval latency but report its duration. Do not use cached judgments in live timing runs. Review provider usage for timed-out requests before declaring final spend.

For service acceptance, run an ingest/search/update/search/restart/search sequence and a concurrent request test. Verify exact source IDs, no mixed revisions, authorization before inference, bounded global concurrency, overload responses, deadline/cancellation cleanup, and explicit upstream failures. Report capacity under concurrent traffic separately from isolated-query benchmark latency.

## Logging and maintenance

Application logging uses UTC ISO timestamps and no per-candidate logging. Aggregate or sample stage/query summaries when concurrent traffic would otherwise exceed 100 lines per second. Include corpus revision, run/query/request IDs, counts, duration, retries, and cost without API keys or raw text. Keep detailed debug traces access-controlled and disabled by default for private data. ERROR messages identify the failed path, configuration, or provider request and how to correct it; WARN denotes a concerning but non-urgent condition. Monitor query p50/p95, admission rejections, upstream failures, timeouts, in-flight requests, corpus age, and usage totals.

Record dataset, prompt, model, and dependency changes in `HISTORY.md`; update `BACKLOG.md` after each milestone. Re-run relevant data/contract tests after changes, and rerun benchmark comparisons when the hierarchy, query construction, prompts, or model changes.

## Open-source packaging

The project uses the [MIT license](LICENSE), copyright 2026 Paul Baclace. Include `LICENSE` in source distributions and the Docker image, and set package metadata to MIT when the package is created. Preserve required notices for third-party dependencies and keep dataset/model source terms with downloaded artifacts. The project license does not replace those separate terms.

Release artifacts should contain code, tests, configuration examples without secrets, and deployment instructions. Fetch datasets/model weights separately; exclude credentials, local corpora, and private query traces. Document that the Jev integration uses the operator's OpenRouter account. No public repository, release, or deployed service has been created by this planning task.
