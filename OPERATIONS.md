# Operations

Updated: 2026-11-13. M7 adds verified SciFact downloads, offline hierarchy/baseline preparation, a browser configuration, and a completed all-300-claim Jev comparison; see [the report](docs/reports/m7-scifact-2026-11-11.md). The extension used USD 19.31 of the additional USD 23 allowance. Total M7 charges are USD 23.27, conservatively USD 23.43 including uncertain-attempt reserves.

Status: M1–M6 implemented, revised 2026-11-10. M6 adds the operator ingestion CLI, MIT package metadata, and Docker packaging. Validation includes real HTTP listeners and process restarts inside the non-root Linux/arm64 test image, with a mocked provider and external networking disabled. The release image also reopens an updated persistent corpus through a read-only bind mount in a new container. An external Linux server, reverse-proxy TLS termination, production capacity, and the upstream TLS origin remain unvalidated. The original pilot and separate recovered/E5 comparison remain in [the recovery/baseline report](docs/reports/m4-recovery-and-baselines-2026-11-08.md); M5/M6 checks incur no API charges. The [README quickstart](README.md#quickstart) provides the short onboarding path, selected diagrams, costs, and evaluation summary; this document contains detailed maintenance instructions. The service defaults to port 9000. Next: offline CI/history review and the user's [fresh-session checkout verification](docs/CLEAN_CHECKOUT.md).

## Development environment

Use the conda environment `decision_RAG_IR` for every host Python command. The obsolete environment was renamed with Conda and its old directory removed at the user's request. The tested interpreter is Python 3.12.16. Activate this environment before running Python or package installation; do not install packages in base.

Initial host setup, run from a terminal authorized to manage the conda installation and safe-chain certificate directory:

```bash
conda create -n decision_RAG_IR python=3.12.16 -y
conda activate decision_RAG_IR
python --version
```

Only run `conda create` if the environment is absent. Install the pinned runtime and build dependencies, then the local package, through Safe Chain into the activated project environment:

```bash
conda activate decision_RAG_IR
aikido-python -m pip install -r requirements.txt setuptools==84.2.1
aikido-python -m pip install --no-build-isolation --no-deps .
```

The user clarified that Safe Chain's container requirement applies to the application's Docker container, not Codex's execution sandbox. Package installation uses Safe Chain outside the sandbox when required; tests use the activated environment's regular Python inside the sandbox. Safe Chain's Python wrapper cannot start in this sandbox because its local proxy listener receives `listen EPERM` on `127.0.0.1`. No wrapper bypass is needed for the authorized test workflow.

```bash
conda activate decision_RAG_IR
python -m unittest discover -s tests -v
```

The project tests use mocked HTTP and do not read the real `.env` or consume API credits. Red runs precede each implementation. The current suite discovers 167 tests; two real-socket/process tests run only in the opt-in Linux test image, and five optional tensor/clustering tests skip when their dependencies are absent. Host validation passed 165 tests with two container-only skips; Linux container validation passed 162 with five optional tensor/clustering skips. `requirements.txt` pins HTTPX/dotenv plus FastAPI, Uvicorn, and their resolved runtime dependencies. Safe Chain installs run outside the sandbox in `decision_RAG_IR`; host tests run inside the sandbox. E5's optional model dependencies remain in `requirements-benchmark.txt` and are unnecessary for serving search.

Use Safe Chain for supported dependency installation commands and in the application Docker build. `safe-chain --help` confirms that this installation configures wrappers; it is not a generic `safe-chain <arbitrary command>` runner. Record exact package versions and model revisions in manifests.

Write UTF-8 files with LF line endings. Keep code changes unstaged and uncommitted until explicitly requested.

## Data preparation

Download the selected upstream dataset archives with HTTPS; record their source revision, retrieval date, checksum, and attribution. Inspect source preprocessing scripts before porting only the required data logic. Do not run an archived project's environment installation as part of loading its data.

Artifact directories are `data/raw/`, `corpora/<corpus_id>/revisions/<revision_id>/`, and `runs/<run_id>/`. Each published revision contains `corpus.sqlite3` and `manifest.json`; `corpora/<corpus_id>/ACTIVE` names the selected revision. These local data directories are ignored by Git. Preserve original archives and evidence IDs. Validate all benchmark relevance-label IDs against the prepared corpus before spending on inference.

SciFact has explicit `decisionrag scifact download` and `decisionrag scifact prepare` commands. Its archive, prepared corpus, and embeddings are downloaded/generated separately rather than committed or bundled in release images. See [the SciFact demo sequence](docs/SCIFACT.md) for optional dependencies, model download, preparation, browser configuration, and billed evaluation commands. The synthetic quickstart remains usable without a dataset download.

The normalized JSONL import contract is one document object per line, encoded as UTF-8. Required fields are `source_id`, `title`, `source_locator`, and a nonempty ordered `passages` list. Each passage requires `source_id`, exact `text`, `source_locator`, and a `section_path` list of strings (which may be empty). Document IDs and evidence IDs must each be unique within the corpus. Identical text under different evidence IDs stays distinct. Blank lines are ignored; an empty file creates an empty corpus. Source locators are stored as metadata and are never fetched.

```json
{"source_id":"membership","title":"Membership cards","source_locator":"fixture://membership","passages":[{"source_id":"replacement","text":"Request a replacement at the membership desk.","source_locator":"fixture://membership#replacement","section_path":["Replacement"]}]}
```

The normalized importer creates document → passage nodes; the MultiDoc2Dial adapter adds category levels using the same parent-linked records. Current validation requires uniform leaf depth, unique IDs, connected acyclic trees, nonempty evidence, and resolvable document provenance. Import/publication retain full text. Retrieval enforces serialized byte fit; a validated snapshot is not proof that every passage fits the provider's token limits.

The following source-checkout example runs without inference and uses an automatically removed temporary corpus:

```bash
conda activate decision_RAG_IR
python - <<'PY'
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

## Operator ingestion CLI

After installing the local package, publish a complete normalized JSONL snapshot:

```bash
decisionrag ingest --input examples/demo-v1.jsonl --corpus-root corpora --corpus-id demo
```

`python -m decisionrag.cli ingest` is the equivalent module command. No credentials, model call, or downloaded dataset are needed. Success emits one JSON receipt with `corpus_id`, `revision_id`, `document_count`, and `node_count`; the manifest records the SHA-256 of the exact UTF-8 input bytes and normalization version. Invalid input, filesystem/SQLite failures, or publication errors return status 1 with an operator error naming the input and corpus path. Raw malformed records and exception messages are not logged.

Run exactly one publisher per corpus at a time. Each input replaces the complete corpus: include every document that should remain. Omitting documents/passages deletes them from the new active snapshot; an empty file intentionally publishes an empty corpus. The synthetic `examples/demo-v2.jsonl` demonstrates an updated stable passage ID, a removed document/passage, and a new document. Use the demo commands only against their own demonstration corpus:

```bash
decisionrag ingest --input examples/demo-v2.jsonl --corpus-root corpora --corpus-id demo
```

Existing searches retain their original revision; new searches see the activated revision without a service restart. Failure before activation preserves the previous corpus. A final directory-sync failure after activation can leave durability uncertain: inspect `ACTIVE` before retrying. Old revisions and failed-build artifacts are retained; the command never prunes, rolls back, or edits published revisions. Ingestion validates hierarchy/provenance but does not guarantee provider token fit; evidence is never truncated. The JSONL fixtures are original synthetic MIT project examples, separate from the supplied public-dataset Jev request/score examples. Follow [the clean-checkout sequence](docs/CLEAN_CHECKOUT.md) in the user's fresh session.

## SciFact download, preparation, and browser demo

Follow [docs/SCIFACT.md](docs/SCIFACT.md) for the complete sequence. The download verifies the fixed official BEIR archive SHA-256, preserves adjacent source/notice files, and reuses only a valid existing file. Preparation executes no downloaded code, validates every benchmark ID/qrel, builds a corpus-only E5 hierarchy, and publishes service snapshots. It requires optional `requirements-benchmark.txt` dependencies and the pinned local E5 safetensors; serving a prepared corpus does not.

Use `service-config.scifact.example.json` to serve the `scifact` snapshot on the ordinary port 9000. This configuration keeps 20 of 50 clusters and choice-reranks twenty abstracts. Download/preparation make no paid calls; searches use the operator's Jev/OpenRouter account. The ten-claim development sample averaged about USD 0.071/search. The browser service does not enforce the separate benchmark dollar cap.

The opt-in `python -m decisionrag.scifact_eval --live` runner records frozen inputs, pruning/attempt traces, paired query intervals, cumulative billing, and shared in-flight/unknown-charge reserves. Keep one such process active per budget directory. The seeded test order permits a budget-limited prefix to extend to all 300 claims without retuning. See [the M7 report](docs/reports/m7-scifact-2026-11-11.md) for actual populations and remaining work; do not compare a partial Jev run against full-test baseline aggregates.

## Binary retrieval from a source checkout

Call `await decisionrag.retrieve.search(corpus, query, judge, policy)` with a captured `open_corpus` reader and an `OpenRouterJudge` sharing the caller-owned HTTP client. A `SearchPolicy` requires `branch_budgets` (one positive integer per non-leaf depth), `max_request_bytes`, `max_stage_candidates`, and `max_calls`. `max_concurrency` defaults to four per query. For a document → passage tree, use a one-element branch tuple; for center → page → passage, use two. Flat evidence uses an empty tuple. Ordinary searches use global top-N branching. The explicit `multidoc2dial=True` policy adds the reference conditional center routing and page memory described below.

These settings are owned by the application/operator. `max_request_bytes` measures the complete UTF-8 envelope, including questions, repeated labels, query, candidates, and source context. It is not a tokenizer or a guarantee of provider acceptance. No production byte threshold is supplied. An individual oversized node requires an explicit ingestion/packing decision; stored text is never truncated. Complete stage packing and candidate/call checks happen before that stage's inference. A mismatch between branch depth and the policy fails when that frontier is reached; earlier stage calls may already have completed.

`max_calls` counts logical judge calls across the query. The adapter's bounded retries can produce additional HTTP attempts, which remain in batch trace metadata. This limit is not a dollar cap. Production admission, process-wide upstream concurrency, and whole-search deadlines are M5 work. Keep any new live run within a separately approved spending budget and OpenRouter key limit.

`SearchResult.results` contains explicit ranks, original evidence/document metadata, independent binary probabilities, response IDs, and request-context hashes. All results use the captured revision. The binary shortlist contains up to twenty candidates before `top_k` (1–20). Set `choice_size` to 2–20 to rerank that prefix in one request, or 0 to disable it (1 also results in no choice call). Choice probabilities, request IDs, and hashes have separate fields; the binary tail retains its order. A choice shortlist that exceeds byte/call limits fails explicitly, never splits or truncates. Ancestor scores are not multiplied into leaf scores. Ties use node IDs; request presentation retains source order.

`max_choice_request_bytes` optionally sets a separate positive byte ceiling for that single choice request; absent it, choice uses `max_request_bytes`. The pilot exposes the same setting as `--max-choice-request-bytes`. This allows a complete choice distribution to exceed an individual binary batch without increasing binary batch sizes or changing stored evidence. Neither ceiling establishes token fit. The M4 training fit check accepted an intact 105,172-byte choice request (25,765 input tokens) through the pinned OpenRouter model; the corrected pilot freezes binary/choice ceilings at 64,000/128,000 bytes.

`SearchResult.stages` holds ordered candidate IDs, batches, and globally retained IDs. Each batch has a SHA-256 hash and byte count for the exact serialized request plus the adapter's result/attempt records. An upstream failure raises `RetrievalError` with partial stage diagnostics and the original `JudgeError` as its cause; it never returns a partial successful ranking. Sibling work is cancelled and drained, and caller cancellation propagates. Inspect failed/cancelled attempts before declaring spend, since their billing may be unknown.

Adapter attempts now include `started_at_utc`, `elapsed_seconds`, `request_bytes`, `transport_events`, and `transport_errors`. Transport events identify connection establishment, TLS negotiation, request writes, response reads, and cleanup. Exception chains contain class names, integer errno, and restricted SSL library/reason tokens. They exclude messages, URLs, headers, trace-info dictionaries, credentials, and query text. These fields are optional/defaulted for older or synthetic attempts; absence of trace events is not proof of connection reuse if the transport does not support tracing.

Cancelled in-flight sibling requests retain an attempt with outcome `cancelled`; cancellation during retry waits retains completed attempt records without inventing a new request. These are separate from initiating network errors. Missing usage remains unknown. The library returns structured diagnostic records rather than emitting per-event log lines. Keep them in protected operator artifacts and use summarized UTC logs in the future service. Do not enable raw HTTP/exception debug dumps, disable certificate verification, or retry unknown-billing calls without accounting for possible duplicate charges.

The [transport diagnostic report](docs/reports/transport-diagnostics-2026-11-06.md) records a 300-request training replay: 0/100 failures with sequential pooling, 1/100 with concurrency-four pooling, and 0/100 with fresh concurrency-four connections. The captured failure was `SSLV3_ALERT_BAD_RECORD_MAC` during response-header reads after a completed request-body write. The origin remains unresolved; this does not isolate a Jev outage or justify a production pool-policy change. Probe cost was USD 0.149958732, bringing total accounted spend under the original USD 4 allowance to USD 3.652243980. Detailed local records are under `runs/transport-diagnostics-2026-11-06/`; the one-shot probe is not a general benchmarking/resume command.

This offline example uses a synthetic judge, creates only temporary data, and sends no HTTP requests. Its small policy values are fixture settings, not production recommendations:

```bash
conda activate decision_RAG_IR
python - <<'PY'
import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
from decisionrag.data import Node, Query
from decisionrag.judge import DecisionResult, Usage
from decisionrag.retrieve import SearchPolicy, search
from decisionrag.store import open_corpus, publish_corpus

class FixtureJudge:
    async def judge_binary(self, state, questions):
        return DecisionResult({key: 0.8 for key in questions}, "fixture-request",
                              "fixture-model", "fixture-provider", Usage(0, 0, None), ())

async def demo():
    nodes = [Node("page", None, "document", "Membership cards", 0),
             Node("passage", "page", "passage", "Replacement", 0,
                  text="Request a replacement at the membership desk.", source_id="original-span")]
    policy = SearchPolicy(branch_budgets=(1,), max_request_bytes=4096,
                          max_stage_candidates=10, max_calls=2, max_concurrency=1)
    with TemporaryDirectory() as directory:
        root = Path(directory)
        publish_corpus(root, "demo", nodes)
        with open_corpus(root, "demo") as corpus:
            result = await search(corpus, Query("q1", "demo", "Replace my card", 10), FixtureJudge(), policy)
            assert result.results[0].rank == 1
            assert result.results[0].node.source_id == "original-span"
            assert result.results[0].node.text == nodes[1].text
            assert len(result.stages) == 2

asyncio.run(demo())
PY
```

Relevant OWASP concerns are prompt injection through untrusted corpus text, resource exhaustion, and disclosure of private evidence/traces. Candidate content is presented as source data and byte/candidate/call limits are enforced; these do not prove resistance to prompt injection or provide HTTP authorization. Keep detailed results/traces protected, and apply the later service's authentication, admission controls, and global budgets before exposing retrieval over the network.

## MultiDoc2Dial preparation and comparison

The local archive is pinned by SHA-256 in `decisionrag.benchmark` and [the source snapshot record](docs/references/multidoc2dial-snapshot.json). Obtain it from the recorded HTTPS URL and place it at `data/raw/multidoc2dial/multidoc2dial.zip`. Keep its source README, attribution, and Apache-2.0 terms; the upstream license is retained at `docs/references/licenses/multidoc2dial-LICENSE`. Preparation reads known ZIP members directly and executes no downloaded dataset code. It checks exact span slices, source mappings, the 488/413/4,110 document/page/passage counts, and the 4,201 validation targets before inference can be considered.

From the repository root, use a new output directory:

```bash
conda activate decision_RAG_IR
python -m decisionrag.benchmark --archive data/raw/multidoc2dial/multidoc2dial.zip --output runs/m4-bm25-final-2026-11-06
```

The command is offline and never loads `.env`. It freezes complete-dialogue samples with seed `20261103`: 12 training dialogues/70 queries and 40 validation dialogues/255 queries for this snapshot. It publishes a local corpus revision and writes separate query and qrel files, original-span mappings, rankings, metrics, counts, source/code/environment hashes, selected IDs, and deviations. Existing artifacts are not overwritten; choose a new directory for another run.

The completed baseline report is `runs/m4-bm25-final-2026-11-06/bm25-report.json`. Recall@1/5/10 was 15.71/45.71/60.00% on the training sample and 22.75/44.71/58.43% on validation, with no failures or unresolved labels. This is the project's exact-ID BM25 baseline, not a reproduction of a published BM25 score. It uses complete source passages with title/heading metadata, Unicode word tokens, case folding, positive RSJ IDF, `k1=1.2`, `b=0.75`, and exact document lengths. The formula has a hand-calculated regression check. Recall and linear-gain nDCG at 1/5/10 were independently checked against pinned NIST `trec_eval` v10.0 for all 325 baseline queries and a graded/failed-query fixture, matching its four-decimal output. Details are in `runs/m4-full-v2-2026-11-06/metric-verification/`.

Conversational navigation uses `RetrievalContext(history=..., recent_pages=...)` explicitly. The core bounds history to five preceding utterances plus the current query. `DialogueQuery` contains no current answer, references, or labels. Create a new `DialogueSession(dialogue_id, corpus_revision)` for each dialogue and configuration, and process turns sequentially. With `multidoc2dial=True` and `branch_budgets=(2, 10)`, retain the leading center, its runner-up when the leader is below 0.8, and the most recent page's center. Page context lists the two distinct memory page IDs; leaf scoring unions selected-page passages with both memory pages and deduplicates IDs. Only completed retrieval moves its winning page to the front. History-only policies leave page memory disabled. Service endpoints remain stateless until an explicit conversational API is added later.

The live comparison command is disabled unless `--live` is explicit:

```bash
python -m decisionrag.pilot
```

The user approved and ran this training smoke command under a USD 0.10 threshold:

```bash
python -m decisionrag.pilot --live --artifacts runs/m4-bm25-final-2026-11-06 --output runs/m4-smoke-2026-11-06 --split train --max-queries 10 --max-request-bytes 64000 --max-cost-usd 0.10
```

This smoke uses the full corpus and the same ten training queries with binary-only and twenty-option choice policies, with separate dialogue memory. Its final query was recovered after a TLS read failure; all twenty successful final query results are retained alongside the original failed attempt. Conservative accounted spend was USD 0.097101144, confirmed against the key's daily usage counter. The [smoke report](docs/reports/m4-smoke-2026-11-06.md) distinguishes original failures, continuation results, incomplete interrupted-stage billing, and timing populations. Do not rerun it against the existing output directory or assume its approval covers a full pilot.

The byte ceiling is an initial experiment setting, not a verified token limit. Truncating to ten queries makes this a smoke check, not the full dialogue pilot. Omit `--max-queries` only after approving a full run; use `--split validation` after freezing development configuration. Each invocation needs a new output directory. Live HTTP may require normal sandbox escalation; offline tests remain inside the sandbox. Direct SSL read failures are now handled as sanitized transport failures; do not disable certificate verification to recover a connection.

The pilot records its manifest before inference, disables adapter retries, and checks shared reported spend before every binary/choice batch. It stops on retrieval/authentication/model errors or unknown billing. Concurrent/in-flight requests can still exceed the threshold; OpenRouter key limits remain the billing backstop. JSONL rows are flushed per attempted query, preserving failures, model/request metadata, request hashes, separate scores, pruning coverage, and measured latency including waits. Failed queries remain in labeled denominators; unattempted queries are listed separately. A comparison is marked incomplete if either configuration stops early. Unknown costs remain unknown; known reported cost is a lower bound in that case.

Complete comparisons include Recall@1/5/10 differences for choice versus binary and each versus BM25, with 95% percentile intervals from 2,000 paired bootstrap draws resampling whole dialogues (seed `20261103`). Failed queries contribute zero recall. Incomplete runs do not emit paired intervals. The runner loads and verifies the matching BM25 query IDs before inference and reports BM25 on the exact selected smoke/pilot subset, so a ten-query navigation smoke is never compared to the entire 70-query baseline. A tiny training smoke only establishes fit/cost behavior; the full report and comparative error analysis are still required for the architecture experiment.

The completed full pilot is retained at `runs/m4-full-v2-2026-11-06/`. Training exposed a choice envelope larger than 64,000 bytes; after a successful intact training fit check, the final policy froze binary/choice ceilings at 64,000/128,000 bytes before validation. All seventy original binary training attempts were reused; choice training restarted. Development v1 and its costs remain at `runs/m4-full-2026-11-06/`. Do not mix those earlier choice rankings into the final experiment.

The one-shot continuation controller retained failed queries without replay or memory updates, drained failed connections, and reconciled read-only cumulative key usage before proceeding. All development/probe calls counted against the same new allowance, with a USD 3.95 operational threshold and USD 0.05 reserve. The generic pilot CLI still stops on failures/unknown billing; it has no automatic resume feature. Reuse of continuation scripts requires a new run identity, explicit budget/baseline, model pin, matching source/code hashes, and audited session reconstruction rather than rerunning an existing artifact directory.

Final artifacts include flushed query traces, `full-report.json`, `analysis.json`, explicit `ranked-evidence.jsonl`, cumulative billing checkpoints, `budget-final.json`, seven NIST evaluator checks, exact reconstruction of all 6,741 request hashes/byte counts, and an artifact checksum index. Validation Recall@1 was 22.75/44.71/49.41% for BM25/binary/choice. Choice-versus-binary intervals include zero at all cutoffs. The 38 transport failures require investigation before production; their per-request usage is incomplete even though cumulative billing stayed within the allowance. No further inference is needed to replay the saved metrics or audit source provenance.

Relevant OWASP risks here are supply-chain/unsafe deserialization and information disclosure. The pipeline verifies the dataset archive, reads only fixed members without extracting archive paths, executes no dataset loaders, keeps qrels out of retrieval inputs, and stores detailed run artifacts in ignored operator-controlled directories. The code and data retain their separate license terms.

## Failure recovery and the optional dense baseline

The recovery artifacts at `runs/m4-recovery-2026-11-07/` retain all 38 original failure targets, every recovery attempt, newly billed call records, recovered rankings, and an audit proving that original successful results and the original file hash are unchanged. Reuse requires an exact full-envelope context hash, matching corpus/model, and original pre-query memory. Recovery uses the first successful completion, never the best relevance score. It does not propagate recovered page winners into later original queries. Treat the combined results as an explicitly recovered diagnostic; a fully consistent failure-free conversation would require replaying affected later turns separately.

The one-shot replay permitted up to three recovery attempts per failed query, with a USD 0.25 new-work ceiling and USD 3.95 cumulative operational threshold. All 38 entries recovered in 39 attempts, reusing 151 original judgments and sending 281 new call records. New recovery cost was USD 0.151208736. Current conservative total, including delayed billing and the prior probe, is USD 3.803452716. The scripts preserve failures and unknown usage; they are not a general resume API and must not be rerun against an existing artifact directory.

Precision/MRR/nDCG audits are in `runs/m4-recovery-2026-11-07/metric-verification/`. The pinned NIST evaluator uses complete-qrels denominators and strictly descending rank scores. Precision@1 equals Recall@1 for this single-positive-qrel benchmark; Precision@5 and @10 have ceilings of 20% and 10%. MRR is over the saved top-twenty rankings. The audit includes a graded/failed-query fixture and both original/recovered configurations; no paid calls are needed to reproduce these metrics.

Install optional E5 packages through Safe Chain outside the sandbox, using the project environment:

```bash
conda activate decision_RAG_IR
aikido-python -m pip install -r requirements-benchmark.txt
```

Download only the pinned public model assets with authorized network access. The tracked snapshot fixes file hashes, revision, source URLs, and MIT model-card attribution. It excludes pickle weights and model code:

```bash
python - <<'PY'
import json
from datetime import datetime, timezone
from pathlib import Path
from huggingface_hub import snapshot_download

source = json.loads(Path("docs/references/e5-base-v2-snapshot.json").read_text())
destination = Path("data/models/e5-base-v2")
snapshot_download(repo_id=source["model"], revision=source["revision"],
                  allow_patterns=list(source["files"]), local_dir=destination)
source["downloaded_at_utc"] = datetime.now(timezone.utc).isoformat()
(destination / "source-manifest.json").write_text(json.dumps(source, indent=2) + "\n")
PY
```

Then run offline inside the sandbox, with a new output directory:

```bash
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 python -m decisionrag.dense --artifacts runs/m4-bm25-final-2026-11-06 --model-path data/models/e5-base-v2 --output runs/new-e5-run
```

The runner verifies model/source checksums, captures the frozen corpus and query IDs, and uses only local safetensors with remote code disabled. E5 applies its documented prefixes, masked mean pooling, normalization, and exact full-corpus cosine ranking. Passage metadata/text matches BM25; query utterances are current-first then newest-to-oldest history. It records all 512-token truncations, packages, float32 CPU settings, code/lock hashes, ranks/scores, and paired recall intervals. Labels enter only after ranking. The completed run is `runs/m4-e5-2026-11-08/`: 102/4,110 passages and zero queries were truncated. No paid inference or new `.env` setting is needed. Batched encoding times do not measure per-query service latency.

## Running the M5 search service

The operator must publish a validated corpus first using the ingestion CLI above (or the normalized import/publication functions). The service never fetches a caller-provided URL or accepts a filesystem path in a search request.

Copy `service-config.example.json` to the ignored `service-config.json` and configure permitted corpus IDs and a matching `SearchPolicy` for each. The example's `demo` policy expects a document → passage tree. Its limits are illustrative fixtures, not measured production capacity. Branch budgets must match the hierarchy. `corpus_root` resolves relative to the configuration file; API requests resolve only IDs listed in `policies`.

Add `APP_API_KEY` to the private `.env` or export it in the environment. Use a separate random application credential of at least 32 characters; it must differ from `OPENROUTER_API_KEY`. Generate a value locally with a password manager or `secrets.token_urlsafe(32)` and keep it out of source control and shell history. The service loads only the explicit environment file, with exported variables taking precedence, without shell execution/interpolation or environment mutation. No real `.env` values are created or changed by this implementation.

```bash
conda activate decision_RAG_IR
aikido-python -m pip install -r requirements.txt
cp service-config.example.json service-config.json
```

After publishing the configured corpus and filling in the private credentials, start one process:

```bash
python -m decisionrag.service --config service-config.json --env-file .env
```

The default listener is `127.0.0.1:9000`; `--host` and `--port` allow explicit binding changes. The entry point uses one Uvicorn worker. Put a publicly reachable service behind an HTTPS reverse proxy and apply appropriate connection/request limits there; application admission bounds searches, not all TCP connections. These shared limits are process-local. Do not launch multiple workers/replicas until provider quotas are coordinated. OpenRouter key limits remain the billing backstop; query/call/concurrency bounds are not a dollar cap.

Health checks are local and free of provider calls:

```bash
curl http://127.0.0.1:9000/health/live
curl http://127.0.0.1:9000/health/ready
```

Liveness returns 200 while the process is running. Readiness returns 200 only while accepting searches with available validated snapshots; otherwise 503. Missing/corrupt active corpus files produce an actionable operator log naming the failed path. Readiness exposes no corpus names, filesystem paths, credentials, or provider state. It can remain ready during a provider outage; observe provider failure logs separately.

The client sends `Authorization: Bearer <APP_API_KEY>` with `POST /v1/search`, JSON content type, and this body:

```json
{"corpus_id":"demo","query":"How do I replace my membership card?","top_k":10}
```

A local client example reads the application credential interactively rather than embedding it in command arguments or shell history. A real search invokes the paid backend:

```bash
python - <<'PY'
import getpass
import json
import httpx

key = getpass.getpass("Application API key: ")
response = httpx.post("http://127.0.0.1:9000/v1/search",
                      headers={"Authorization": "Bearer " + key},
                      json={"corpus_id": "demo", "query": "How do I replace my membership card?", "top_k": 10},
                      timeout=40)
response.raise_for_status()
print(json.dumps(response.json(), indent=2, ensure_ascii=False))
PY
```

The response contains `request_id`, `corpus_id`, `corpus_revision`, and `results`. Each result includes explicit rank, original document/passage IDs, title, section path, exact text, and source locator. No model probabilities, navigation traces, tokens, or cost details are returned. Search responses and errors use `Cache-Control: no-store`. The request ID is also in `X-Request-ID`. The API is stateless: caller history, recent pages, model/endpoint changes, and policy overrides are rejected as extra fields.

Authentication runs before body parsing. Invalid/oversized/forbidden input incurs no model calls. Missing/invalid app credentials return 401, disallowed corpus IDs 403, body overflow 413, non-JSON media 415, invalid fields 422, admission overload 429 with `Retry-After`, invalid judgments 502, missing corpus/provider/local budget failure 503, and search deadlines 504. Failed searches return an error object and request ID, never a partial successful ranking. A genuinely empty corpus returns a successful empty result without inference. Client disconnect handling cancels work and uses an internal 499 response after the caller has gone.

`max_active_searches` caps admitted searches, including clients still sending bodies. Excess work is rejected immediately. `max_upstream_requests` caps complete HTTP attempts across all searches and retries; permits are released during retry backoff. The per-attempt timeout also includes waiting for that permit. `search_timeout` covers body reads, limiter waits, retries, and retrieval. On shutdown, Uvicorn stops accepting connections and waits within `shutdown_grace`; lifespan stops application admissions, drains/cancels tracked jobs, and closes the shared client after their cleanup. Each admitted search opens and retains one read-only corpus revision until done.

The entry point configures UTC ISO timestamps for application/server logs, disables access logs and HTTP client per-request INFO logs, and never prints server-side data. Errors report corrective actions and sanitized exception types, HTTP status, SSL reason/errno, and failed transport phases. They exclude raw error messages, credentials, query text, request bodies, and full trace-info dictionaries. Error logs are bounded to ten per second with suppressed counts; shutdown emits aggregate counters. Keep operator logs protected. These controls address OWASP broken-access-control, resource-exhaustion, and information-disclosure risks; they do not establish production capacity or resolve the observed TLS defect.

M5 validation uses HTTPX ASGI requests and injected provider MockTransport, covering core/API source equivalence, authentication/input rejection, actual streamed byte limits, body deadlines, empty/missing corpora, concurrent admissions/global limits, retry backoff, caller cancellation/disconnect, provider-error sanitization, and graceful/forced shutdown. M6 adds real Uvicorn listeners/process restarts in the Linux test image and read-only persistent corpus mounts in the release image. Reverse-proxy TLS termination, a remote deployment host, and production capacity remain unvalidated.

## Browser search page

After starting the service, open `http://127.0.0.1:9000/` in your own browser (or the HTTPS service URL). Enter the separate `APP_API_KEY`, click **Load corpora**, choose a corpus, enter a query, select 1–20 passages, and click **Search**. **Cancel search** aborts an in-flight request. Results show exact passage text, section/source details, corpus revision, and request ID. The page uses the existing authenticated search API; real searches incur provider charges. Page/asset loads and authenticated `GET /v1/corpora` discovery make no provider calls.

The page never receives the OpenRouter key and does not save the application key to browser storage, cookies, or URLs. **Clear key** and page navigation clear credentials/visible results. Corpus discovery uses the same authentication/lifecycle boundary as search and reveals only permitted IDs and the query length limit. Packaged local assets need no Node runtime, CDN, or frontend build. OWASP XSS/information-disclosure controls include text-only rendering of evidence/metadata, HTTP(S)-only source links, a restrictive Content Security Policy, frame denial, no-referrer/no-store headers, and an explicit asset whitelist. Browser interactions should be checked manually using [the browser sequence](docs/BROWSER_CHECK.md); do not launch/control Chrome in this session.

## Running the M6 container

Build against a local Docker daemon and run the offline test target:

```bash
docker build -t decision-rag-ir:local .
docker build --target test -t decision-rag-ir:test .
docker run --rm --network none --read-only \
  --tmpfs /tmp:rw,noexec,nosuid,size=128m decision-rag-ir:test
```

The default release target contains the installed wheel, MIT license, secret-free config example, and synthetic fixtures. It runs as UID/GID `10001:10001`, with one service process. The Python base is pinned by multi-architecture digest; the Safe Chain 1.5.27 binary is checksum-verified from its versioned release. Exact Python runtime/build dependencies install through Safe Chain's `pip` shim inside the build stage. The final image omits Safe Chain/build caches and generated proxy CA keys, the source checkout, test harness, actual credentials, downloaded corpora/models, and private traces. Change dependencies by rebuilding through the protected build stage. No credentials are needed to build. `.dockerignore` allows only required code, metadata, tests, and synthetic/configuration examples into the context.

The test target adds tests and enables the opt-in real-process/socket checks. It runs non-root with a read-only root filesystem and writable `/tmp`, with external networking disabled and a mock provider. Checks cover installed commands, real HTTP, old/new revisions during publication, invalid-input safety, exact updated source text/deletions, and process restart persistence. Uvicorn can re-raise SIGTERM after shutdown; the tests require its shutdown-complete log rather than assuming exit code zero. Linux/arm64 was validated through Docker Desktop. The base/Safe Chain pins support amd64 too, but amd64 execution and an external Linux host have not been tested here.

For service operation, create an operator-owned corpus directory and a local `service-config.json` from the example if absent. Keep `corpus_root` as `corpora`, resolving to `/app/corpora` relative to the mounted `/app/service-config.json`. Publish with the host CLI above, or the image's operator command with a writable mount (the invoking non-root user must own the new directory):

```bash
mkdir -p corpora
docker run --rm --network none --user "$(id -u):$(id -g)" \
  --mount "type=bind,src=$PWD/corpora,dst=/app/corpora" \
  --entrypoint decisionrag decision-rag-ir:local ingest \
  --input /app/examples/demo-v1.jsonl --corpus-root /app/corpora --corpus-id demo
```

Ensure UID 10001 can read/traverse published corpus files and configuration; only the operator should have write access. Supply the separate keys through the private host `.env` using Docker's `--env-file`. Docker reads this file on the host; it is never copied or mounted into the image. Environment values remain accessible to the Docker administrator, so restrict Docker access and never attach raw inspection output to an issue.

```bash
docker run --detach --name decisionrag --restart unless-stopped \
  --read-only --cap-drop ALL --security-opt no-new-privileges \
  --tmpfs /tmp:rw,noexec,nosuid,size=64m --stop-timeout 15 \
  --env-file .env --publish 127.0.0.1:9000:9000 \
  --mount "type=bind,src=$PWD/corpora,dst=/app/corpora,readonly" \
  --mount "type=bind,src=$PWD/service-config.json,dst=/app/service-config.json,readonly" \
  decision-rag-ir:local
```

Real searches need outbound HTTPS to OpenRouter; do not disable networking on the real service. Health/authentication rejection incur no provider calls. The Docker healthcheck probes local readiness, which can remain healthy during provider outages. Mount the entire corpus directory rather than `ACTIVE` so atomic replacement stays visible. A restart/new container with the same directory retains the active snapshot; the read-only service sees operator publications without restarting. Preserve old/in-use revisions. Stop/restart only your own container, allowing at least twice the configured `shutdown_grace` plus cleanup margin; the example's 15 seconds covers its five-second grace. See [Docker bind-mount semantics](https://docs.docker.com/engine/storage/bind-mounts/).

On a public host, terminate HTTPS at the host reverse proxy and forward to the loopback publication. An Nginx `server` block can use `listen 443 ssl`, the operator's real certificate/key paths, `ssl_protocols TLSv1.2 TLSv1.3`, and `location / { proxy_pass http://127.0.0.1:9000; proxy_http_version 1.1; proxy_read_timeout 35s; proxy_next_upstream off; proxy_request_buffering off; }`. Preserve Authorization; avoid logging headers or bodies. Set body/connection limits appropriate to the application. Keep proxy timeouts above the search deadline and avoid automatic whole-search retries that can duplicate paid work. This is integration guidance, not a deployed/tested proxy configuration. Hostname/certificates and traffic targets remain operator decisions. See [Nginx proxy directives](https://nginx.org/en/docs/http/ngx_http_proxy_module.html) and [TLS directives](https://nginx.org/en/docs/http/ngx_http_ssl_module.html).

OWASP risks include information disclosure, supply-chain failures, and broken access control. These controls exclude secrets/private artifacts, protect dependency installs, and restrict the non-root reader to authenticated configured corpora and read-only storage. They do not replace the Git-history/hosted-artifact publication review or establish provider reliability, token capacity, or production throughput.

## Server deployment

The confirmed deployment target is a Docker container on one Linux server, serving one trusted application and one shared corpus. M6 provides the container, persistent corpus mount, operator ingestion CLI, reverse-proxy guidance, and offline update/restart validation. Actual host provisioning, certificates, and deployment require target host details. The eventual corpus and its capacity/freshness requirements are unknown; operator-run complete-snapshot builds remain the initial update policy.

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

Copy `.env.example` to `.env` and fill in `OPENROUTER_API_KEY` locally. `.env` and `.env.*` are ignored by Git, with `.env.example` explicitly included. Keep the actual key out of tracked files, request traces, and shell history. On a new setup:

```bash
cp -n .env.example .env
chmod 600 .env
```

`load_api_key()` reads only the explicit `.env` path in the working directory (or a path supplied by the operator). An exported `OPENROUTER_API_KEY` takes precedence. Parsing does not execute shell commands, expand variables, search parent directories, or modify the process environment. A blank key produces a configuration error before HTTP. Run the documented commands from the repository root.

The adapter targets the fixed HTTPS endpoint `https://openrouter.ai/api/alpha/decisions` and model `typesafe/jev-1.13`, with provider fallbacks and redirects disabled. Binary requests identify candidates in question instructions; choice requests include all options in a single criteria map. The caller supplies state containing those candidates. See the [OpenRouter Decisions contract](https://openrouter.ai/docs/api/api-reference/alphadecisions/submit-a-decisions-request).

Application code supplies a shared `httpx.AsyncClient` to `OpenRouterJudge(client, api_key)` and owns its lifetime. Call `await judge.judge_binary(state, questions)` or `await judge.judge_choice(state, options)`, where the mapping keys are candidate IDs and values are question instructions or option descriptions. Each result contains probabilities, returned model/provider, response ID, typed usage, and per-attempt metadata. Binary probabilities remain independent; choice probabilities must sum to one within absolute tolerance `1e-6`. Duplicate JSON keys, missing/extra answers, incorrect types, invalid probabilities, and malformed usage fail explicitly. Missing cost is `None`, never zero. Response ID/provider are optional in the published API schema; the adapter preserves absent values as `None`, while the live verification requires them for tracing.

The first fully validated response binds the judge instance to the returned model ID, accepting the requested alias or its dated revision. A different model or subsequent revision change raises `ModelChanged`; the run caller must stop and preserve its partial report. The adapter does not silently switch models.

Default limits are three attempts, 30 seconds per attempt, and 60 seconds total for HTTP and backoff. These are initial adapter defaults, not measured production capacity. Retryable status codes are 408, 429, 500, 502, 503, 504, 524, and 529; transport failures/timeouts also retry within the same bounds. `Retry-After` accepts seconds or an HTTP date. Otherwise delays begin at 0.5 seconds and double up to 8 seconds. A retry that cannot fit the remaining deadline fails immediately. Authentication, credit, permission, malformed-request, and malformed-judgment errors are not retried. Caller cancellation propagates. Exceptions retain attempt records but omit raw upstream bodies and transport messages.

This includes `SSLV3_ALERT_BAD_RECORD_MAC`, whether raised directly as `ssl.SSLError` or wrapped in an HTTPX transport error. Three attempts means the original request plus at most two retries, resending the identical serialized batch rather than restarting the whole search. The M5 service defaults to `upstream_attempts=3`, including in the example configuration, within its whole-search deadline (30 seconds in the example). A deadline, cancellation, or a lower operator-configured attempt count can stop retries earlier. Persistent TLS failures become explicit search errors. The historical pilot, transport probe, and synthetic contract check deliberately used one attempt; they do not establish the service retry policy. Failed attempts may already have been processed or billed upstream; missing usage remains unknown. Keep TLS verification enabled and use only sanitized diagnostic fields in protected logs.

On 2026-11-10 the user approved an additional USD 3 for this and subsequent work, extending the previous USD 4 allowance to USD 7 total. The last reconciled accounted spend was USD 3.803452716 on 2026-11-08; this is a historical checkpoint, not a fresh balance check. Reconcile cumulative usage and set an appropriate run threshold/reserve before more paid work. The SSL retry regression checks use MockTransport only and incur no API charges.

The standalone contract check is disabled by default, even if a key exists:

```bash
python -m decisionrag.check_openrouter
```

After configuring credentials and a key spending limit in OpenRouter, choose a small approved budget and explicitly enable the check. For example, the following requests a USD 0.01 stop threshold; the example is not authorization to run it automatically:

```bash
python -m decisionrag.check_openrouter --live --max-cost-usd 0.01
```

The live check sends up to two requests (multiple binary judgments, then one choice distribution), uses only synthetic text, and disables retries. It verifies returned metadata, usage/cost accounting, stable model identity, and that the explicitly relevant passage outranks an unrelated one. It emits one JSON line per completed/failed stage so a failure retains earlier results. Redirect the report to a protected file under `runs/` when actually performing the check.

The local budget is checked against reported cost after each response and before another request; it is not a hard pre-request billing guarantee. An in-flight request may exceed it, and a timeout may still be billed. Use the OpenRouter key's spending limit as the backstop and inspect account usage after a failure or missing-cost report.

On 2026-11-05, the user approved a USD 0.01 live-check threshold. The sandbox request failed at the transport layer; an approved run outside the sandbox passed both requests with model `typesafe/jev-1.13-20260917` through TypeSafe. Binary probabilities were 0.98/0.01 and choice probabilities 1.0/0.0 for relevant/unrelated passages. Reported combined usage was 802 input tokens, 67 output tokens, and USD 0.000033684. The local report is `runs/m2-contract-2026-11-05/report.json` (ignored by Git). This verifies the small synthetic contract, not production token limits, quotas, or latency capacity.

Relevant OWASP concerns for M2 are supply-chain failures, unsafe consumption of upstream APIs, and secret exposure. Dependencies are installed through Safe Chain and pinned; response shapes are validated; the destination is fixed HTTPS; redirects and model fallbacks are disabled; raw upstream errors and credential values are excluded from adapter error messages. This does not provide the future search API's authentication or process-wide admission controls.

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

The project uses the [MIT license](LICENSE), copyright 2026 Paul Baclace. M6's `pyproject.toml` declares MIT and includes `LICENSE` in source/wheel artifacts; the release image also contains it and the MIT OCI label. The source archive includes tests, fixtures, configuration examples, and operations/reference documents; the installed wheel contains only project modules and package/license metadata. Runtime dependencies retain their installed license metadata, and dataset/model source terms stay with separately downloaded artifacts. The project license does not replace those separate terms. Neither package nor image has been published to a registry.

Release artifacts should contain code, tests, configuration examples without secrets, and deployment instructions. Fetch datasets/model weights separately; exclude credentials, local corpora, and private query traces. Document that the Jev integration uses the operator's OpenRouter account. No public repository, release, or deployed service has been created by this planning task.

The first-public-preview tasks are tracked in `BACKLOG.md`: complete M6, provide a descriptive README and clean-checkout quickstart with a small synthetic corpus, verify license/artifact contents, review repository history and any hosted build logs/artifacts for sensitive material, and provide an automated offline test check. Existing `.gitignore` rules protect local working files but do not establish that history is safe to publish. Document the unresolved TLS origin and unmeasured production capacity as preview limitations. The optional SciFact experiment and broader benchmark claims can follow publication. Changing repository visibility requires a separate explicit instruction.
