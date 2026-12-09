# DecisionRAG implementation design

Status: M1–M6 implemented through 2026-11-10. M6 adds the operator full-snapshot ingestion CLI, MIT source/wheel metadata, and non-root Docker packaging with Safe Chain build installs. Real HTTP/process acceptance in the Linux/arm64 test image verifies revision isolation, updates/deletions, invalid-import safety, and restart persistence using a mock provider; separate release containers reopen persistent read-only corpus mounts. The 142-test suite passes with environment-specific optional skips. No M5/M6 API charges or external deployment occurred. M4's recovered choice Recall@1 remains 54.51% versus E5's 25.49% on the same 255 queries; the historical USD 3.803452716 checkpoint and limitations are in `docs/reports/m4-recovery-and-baselines-2026-11-08.md`. Next: public-preview README/CI/history review and the user's clean-checkout verification. External host/proxy validation, production quotas/capacity, general request/token limits, and the TLS origin remain unresolved.

Build a server-side search engine that navigates document hierarchies using Jev through OpenRouter and returns ranked source passages. Ingest documents, persist a searchable hierarchy, and expose a query API. A small MultiDoc2Dial experiment checks architectural fidelity and establishes a regression baseline; reproducing the entire paper is not a prerequisite for the service.

Confirmed direction: an open-source server-side search engine under the MIT license, a small benchmark first, and Jev through OpenRouter. One trusted application searches a shared corpus. Deployment is a Docker container on one Linux server. Search returns evidence; answer generation can be a separate consumer later. The benchmark and HTTP service must call the same retrieval core.

Proposed implementation: Python 3.12, FastAPI, one asynchronous application process in the container, a persistent local corpus volume, and operator-run batch ingestion. The eventual corpus is intentionally unspecified. Formats, size, update freshness, traffic, latency targets, and spending limits remain open; batch ingestion is an initial proposal rather than a confirmed freshness requirement. These unknowns do not prevent implementing the shared retrieval core, normalized import contract, and first benchmark. Measure capacity and select corpus-specific parsers when a real collection is chosen.

## Open-source distribution

Project code and documentation use the [MIT license](LICENSE), with copyright attributed to Paul Baclace, beginning in 2026. Include the license in source distributions and the Docker image, and set package license metadata to `MIT` when packaging is implemented. The canonical license text is published by the [Open Source Initiative](https://opensource.org/license/mit).

The open-source implementation includes the retrieval engine, API, ingestion tools, tests, and deployment instructions. Running the Jev backend requires the operator's OpenRouter account and credentials. Datasets, model weights, and dependencies retain their own licenses; download them separately and preserve applicable notices rather than treating them as project-owned MIT material. Keep credentials, downloaded corpora, and private query traces out of release artifacts.

## Dataset choices

| Dataset | Structure and size | Role and input format |
| --- | --- | --- |
| MultiDoc2Dial | Government help centers, pages, and structure-based passages. The DecisionRAG preparation produces 4 centers, 413 pages, and 4,110 passages. | Initial architecture check and service fixture; original document/dialogue JSON, normalized locally. |
| BEIR SciFact | 5,183 scientific abstracts; 300 test queries. No supplied corpus-level topic tree. | Completed M7 constructed-hierarchy test; BEIR `corpus.jsonl`, `queries.jsonl`, and `qrels/*.tsv`. |
| Natural Questions, DAPR edition | 108,626 Wikipedia pages, 2,682,017 paragraphs, and 3,610 test queries. Page membership exists; a topic hierarchy does not. | Later alternative for comparison with the paper at scale; DAPR corpus/query/qrel records. |

Sources: [DecisionRAG, Appendix A](https://arxiv.org/html/2610.35868v1#A1), [MultiDoc2Dial upstream](https://github.com/IBM/multidoc2dial), [BEIR SciFact card](https://huggingface.co/datasets/BeIR/scifact), and [DAPR card](https://huggingface.co/datasets/UKPLab/dapr).

SciFact adds a different difficulty: evidence can support or contradict a claim, and a constructed cluster may hide the relevant abstract. Treat a complete abstract as the retrievable evidence unit so that evaluation matches BEIR's document qrels. Sentence retrieval and claim-verdict generation would be separate tasks. Some abstracts have internal structure, but this does not supply a topic hierarchy over the collection. The original SciFact task and BEIR use different split conventions; use BEIR's named splits and qrels consistently. [SciFact data schema](https://github.com/allenai/scifact/blob/master/doc/data.md)

The two datasets differ in domain, query style, and evidence units. Their absolute scores cannot isolate the effect of hierarchy. Within-dataset ablations will make that comparison.

## Relationship to the paper

DecisionRAG traverses a corpus tree using shared-context binary relevance judgments, prunes to a budget at each stage, then optionally applies a multiple-choice judgment to a shortlist. Binary probabilities are independent yes/no distributions; choice probabilities compete within one shortlist. Pruning is irreversible. These are the method's core requirements. [Paper, Sections 3.2–3.4](https://arxiv.org/html/2610.35868v1#S3)

MultiDoc2Dial's reference settings are ten selected pages, the six latest dialogue turns, and up to two recently retrieved pages. Center routing retains the leader, the runner-up when the leader is below 0.8, and the most recent page's center. The final choice shortlist is twenty. The paper reports R@1/5/10 of 47.4/76.2/83.6. These are reference values, not acceptance guarantees. [Appendices B and C](https://arxiv.org/html/2610.35868v1#A2)

Keep reference settings in one explicit benchmark configuration. Request splitting, the SciFact tree, and its extractive descriptions are project choices. Record deviations in every report; a subset run is a pilot, not a full reproduction. Structural tests establish that the algorithm is implemented correctly; a partial benchmark supplies empirical evidence that it retrieves useful material. Matching a published score alone cannot prove architectural correctness.

## Architecture and data contract

```mermaid
flowchart LR
    A[Documents or public dataset] --> B[Ingest and build hierarchy]
    B --> C[Validated corpus revision]
    C --> S[Persistent corpus store]
    U[Calling application] --> H[Authenticated search API]
    H --> E[Shared retrieval core]
    S --> E
    E --> F[Context builder and bounded requests]
    F --> G[OpenRouter Jev Decisions API]
    G --> E
    E --> H
    Q[Benchmark queries] --> E
    E --> R[Evaluation report]
    J[Separate relevance labels] --> R
```

Queries carry text and permitted prior conversation only; qrels go exclusively to evaluation. In code, use separate query and relevance-label objects so the retriever cannot accidentally consume annotations.

Use plain dataclasses and a SQLite file per immutable corpus revision on a local persistent volume. JSONL is an import/export format, not a second authoritative store. Store parent/child links, descriptions, leaf text, and provenance with an index on parent and source order; read descriptions and selected leaves as needed. Query serving opens published snapshots read-only. [SQLite read-only mode](https://www.sqlite.org/uri.html)

Separate ingestion, retrieval, and evaluation in the same codebase. A CLI and the HTTP handler call the same core with the same corpus revision and search policy. A vector database, distributed scheduler, and plugin framework are unnecessary for the proposed first deployment. A later storage change can preserve the corpus revision and search contracts.

| Record | Required fields |
| --- | --- |
| Corpus revision | `corpus_id`, immutable `revision_id`, schema version, source/build manifest, hierarchy/config hash, and validation status. |
| Document | Stable source ID, title, source locator, content hash, and ordered source sections/passages with locators. |
| Node | `node_id`, `parent_id`, `kind`, `description`, `order`; leaves also carry full `text` and original `source_id`. |
| Query | `query_id`, `corpus_id`, query text, requested result count; benchmark calls may also supply preceding turns and retrieval state. |
| Relevance label | Query ID, original evidence ID, relevance grade; stored separately. |
| Ranked result | Original evidence/document IDs, corpus revision, rank, passage text and source locator; internal records also retain binary/choice probabilities and request IDs identifying each score's context. |
| Run manifest | Dataset revision/checksums, normalization version, hierarchy hash, selected query IDs, prompt/config hashes, seed, package lock hash, requested/returned model, and runtime environment. |

Validate duplicate IDs, missing parents, cycles, unreachable leaves, and unresolved qrels during preparation. Preserve original evidence IDs and original text. A duplicate text under a different evidence ID remains distinct for the primary metric. Keep deterministic source ordering; use node IDs to break score ties.

The initial trees have uniform leaf depth: center → page → passage, and cluster → abstract. Retain a parent-linked representation so a future heading stage can be added without changing storage; defer mixed-depth traversal until a selected dataset needs it.

## Ingestion and corpus updates

The service accepts a prepared corpus, not an arbitrary URL fetched during search. The first import contract is normalized JSONL containing stable document IDs, titles, provenance, and ordered sections/passages. Dataset adapters preserve original passage IDs and segmentation. New document formats get a parser only when the actual collection requires one; PDF/OCR, web crawling, and office-document extraction are not implied requirements.

Use existing categories and headings when available. If the corpus has no useful higher-level organization, construct it offline using the proposed SciFact experiment below. The store always exposes the same navigation tree regardless of its origin. Hierarchy construction, embeddings, and any future summary generation happen during ingestion, outside the request path.

In the implemented first version, an operator supplies a complete corpus snapshot through `decisionrag ingest` and builds a new revision. The builder validates IDs, nonempty text, provenance, and tree connectivity before publication, preserving exact evidence and recording the input digest. Serialized byte/candidate/call fit is checked against the actual query during retrieval, not guaranteed by ingestion; general provider token limits remain unverified. Oversized evidence fails explicitly without truncation. A future corpus-specific splitting policy must preserve source locators and must not silently alter benchmark passages.

Finish and close the new database, validate it, and durably write its manifest before atomically replacing the small `ACTIVE` revision file on the same filesystem. Do not overwrite or rename the database used by current queries. One publisher at a time is sufficient initially. Each admitted search captures one revision; all stages and returned passages use it. A failed build leaves the active revision unchanged. A reader detects a new active revision on the next request. Keep older revisions until their requests finish. [SQLite file-lifecycle cautions](https://www.sqlite.org/howtocorrupt.html)

Changed documents and deletions appear in the next complete snapshot. New requests after activation see the new contents; already admitted requests may finish against their captured revision until their deadline. This update policy needs confirmation against the user's freshness needs. Frequent incremental ingestion would change the builder and publication workflow, while preserving the query contract. Rollback is an explicit operator action to a retained validated revision; it can also restore previously removed content.

## Search service contract

Implemented M5 HTTP surface:

| Endpoint | Behavior |
| --- | --- |
| `GET /` | Browser search shell without embedded credentials or corpus data; authentication is supplied interactively. |
| `GET /assets/{name}` | Only the packaged script and stylesheet, with restrictive browser security headers. |
| `GET /v1/corpora` | Authenticated configured corpus IDs and query length limit; no corpus/provider probe. |
| `POST /v1/search` | Authenticate, resolve the authorized corpus and active revision, validate the query and result count, run retrieval, and return ranked source passages. |
| `GET /health/live` | Process health, with no model call. |
| `GET /health/ready` | Reports whether configuration and an active validated corpus are available; does not incur paid inference. |

Example request:

```json
{"corpus_id":"demo","query":"How do I replace a lost document?","top_k":10}
```

The response contains `request_id`, `corpus_id`, `corpus_revision`, and `results`. Each result has `rank`, `document_id`, `passage_id`, `title`, `section_path`, `text`, and a source locator. Return exact stored text. Keep model probabilities, full navigation traces, token counts, and billing details in protected operational records rather than exposing them as a purported globally calibrated relevance score.

The initial service is stateless across searches. Paper-specific dialogue history and the recent-page notepad belong in the benchmark adapter and are explicitly passed to the core; they are not hidden global server state. If conversational search becomes a product requirement, add a bounded explicit history contract and define its authorization/lifetime separately.

Use an application credential distinct from `OPENROUTER_API_KEY`, authenticated over HTTPS, for the trusted application. That credential grants search access to the shared corpus. Only configured corpus identifiers resolve to storage; the request cannot select filesystem paths, model endpoints, credentials, prompts, or navigation budgets. Bound query length and `top_k` (proposed range 1–20); reject invalid input before model calls. Keep ingestion and revision activation in the operator CLI initially.

The service reads a separate `APP_API_KEY` of at least 32 characters and explicit operator JSON settings. Authentication precedes body parsing. The actual streamed body is byte-bounded, query fields use strict types with extra fields forbidden, and `top_k` is 1–20. Application keys and upstream keys cannot be equal. Search responses/errors carry a generated request ID and `Cache-Control: no-store`. Health endpoints expose minimal status without authentication or paid calls; readiness checks the configured local snapshots rather than provider reachability.

Return explicit errors: 401 for missing/invalid credentials, 403 for a disallowed corpus, 422 for invalid query input, 429 for admission limits, 502 for invalid upstream judgments, 503 for unavailable corpus/provider, and 504 for the request deadline. A failed stage returns an error with a request ID, not a successful empty or partial ranking. A valid empty corpus may return an empty result set without inference. Error bodies must not expose secrets or upstream request text.

At startup, open the shared HTTP client and initialize the corpus reader and global limits. At shutdown, stop admitting requests, drain within a deadline, cancel remaining work, and close resources. Use FastAPI's lifespan mechanism for this ownership. [FastAPI lifecycle](https://fastapi.tiangolo.com/advanced/events/)

M5 captures a fresh read-only snapshot reader per search and closes it after retrieval or cancellation. A process-owned client facade holds one global permit around each complete HTTP attempt, releasing it during retry backoff. Admission rejects excess searches immediately with 429. The whole-search deadline includes body reads, limiter waits, retries, and retrieval. The server entry point uses one worker and bounds Uvicorn's shutdown wait; lifespan independently drains/cancels tracked jobs before closing the client. An observed client disconnect cancels retrieval and uses an internal 499 response for cleanup. Oversized bodies return 413; unsupported content types return 415. Missing local corpus files keep readiness at 503 without paid probes; invalid configuration/credentials prevent startup.

## Retrieval behavior

1. Construct the query from allowed inputs and enumerate the root's children.
2. Build a fresh state containing the query and the candidate descriptions in source order. Each binary question explicitly names its candidate. Evaluate the whole stage, then select the retained nodes globally across all batches. Expand only those nodes.
3. Repeat until the frontier consists of evidence leaves. Score complete leaf text with its source context. Take the best `r = 20` leaves across the frontier, or all leaves if fewer exist. For the API, retain this internal shortlist and return the requested `top_k` after ranking.
4. If enabled, present the first `m = min(20, r, result_count)` leaves together in one choice request, in source order. Use its option probabilities to reorder that shortlist. Keep the remainder in binary order. Skip choice when fewer than two results exist.
5. Return original evidence IDs and source text from the captured corpus revision. Internally record candidates, batches, scores, and retained branches for authorized diagnostics. For conversational benchmark runs, update the recent-page list only after a successful completed retrieval.

Keep binary and choice scores in separate fields; never sort a mixture of them as if they shared a scale. Do not normalize binary scores across candidates or multiply ancestor scores into every leaf by default. Preserve the final rank explicitly when exporting results.

The retriever returns a ranking even when scores are low. It makes no answerability or factual-truth guarantee. An abstention threshold would require a separate labeled evaluation and is outside the initial search contract.

`decisionrag.retrieve.search` accepts an already-open corpus revision, a query without labels, a judge, an operator-owned `SearchPolicy`, and optional explicit `RetrievalContext`. Branch budgets are specified per non-leaf depth; each stage selects globally, then expands retained parents in source order. Final binary selection retains twenty evidence nodes independently of `top_k`, which only controls returned results after optional choice reranking. Choice only reorders its binary prefix; its probabilities and provenance stay separate. Traces associate original node IDs with request IDs and SHA-256 hashes of exact serialized requests; no raw request state is copied into traces. Dialogue adapters create separate `DialogueSession` instances per dialogue/configuration/revision, and update page memory only after successful completed retrieval.

## Jev through OpenRouter

Use a small asynchronous HTTP adapter with two methods: `judge_binary(state, questions)` and `judge_choice(state, options)`. Use the documented Decisions endpoint, not chat completions:

```text
POST https://openrouter.ai/api/alpha/decisions
Authorization: Bearer <OPENROUTER_API_KEY>
model: typesafe/jev-1.13
```

The request contains `model`, `state`, and `questions`. Binary questions use `type: noul`; read `answers[question_id].noul`. Choice questions use `type: choice` and a criteria map; read the complete `probabilities` map. Save response `id`, `model`, `provider`, and `usage`, including cost when available. [OpenRouter API contract](https://openrouter.ai/docs/api/api-reference/alphadecisions/submit-a-decisions-request)

Question-map keys identify responses but are not themselves model instructions. Put the visible candidate label in each question's instructions and in the state. Questions are judged independently against the same state, so all candidates in a batch must appear in that state. [TypeSafe question semantics](https://docs.typesafe.ai/primitives)

The first live integration check will use synthetic public text to verify multiple binary questions, a choice distribution, ID mapping, the returned model version, and usage accounting. Set `provider.allow_fallbacks` to `false` for benchmark requests. Documentation is verified; account access and live responses are not. If the requested model is unavailable, stop and report it rather than silently changing models. Stop a run if its returned model version changes, preserving the partial report.

Validate that every requested answer is present exactly once, has the expected type, and contains finite probabilities in [0, 1]. A choice distribution must cover exactly its supplied options and sum to one within numeric tolerance. Do not fabricate zeros for omitted answers. A failed batch fails the query; benchmark failures must remain visible.

Use bounded retries for rate limits, transient server failures, and timeouts, with a total deadline and `Retry-After` where provided. Do not retry invalid credentials, exhausted credits, or malformed requests without correction. Record attempts and costs; a timed-out request may still have been billed.

## Request sizing and performance

TypeSafe currently documents two default limits: 64k tokens for the state plus all questions, and 32k for the state plus any single question. Choice supports up to 255 options. These are upstream limits; verify OpenRouter's effective limits before relying on them. TypeSafe's optional long-context header is not assumed to pass through OpenRouter. [Model limits](https://docs.typesafe.ai/models), [choice limits](https://docs.typesafe.ai/primitives/choice)

The batcher must budget the entire serialized request, including question and option text. Verifying a compatible tokenizer or provider token-count facility is an integration task; a characters-per-token guess is not an exact limit check. Until that is resolved, use conservative measured batches for the integration experiment and treat provider overflow as an explicit failed configuration.

M3 uses a caller-supplied `max_request_bytes` ceiling over the exact UTF-8 request envelope, sharing serialization with the adapter. It preserves parent groups when they fit and splits larger groups in source order. A whole stage is packed before any of its requests are sent, so an oversized late candidate fails that stage before scoring any candidate. This bounds payload bytes, not provider tokens; the threshold has no production default. `max_stage_candidates` and `max_calls` also fail a stage before sending it if it would exceed policy. `max_calls` counts logical judge invocations; bounded adapter retries can create additional HTTP attempts, retained in traces. Process-wide admission, end-to-end deadlines, and coordinated provider attempt/spending budgets remain later service/run work.

Keep page groups together when they fit, preserve order when splitting, and cover every candidate exactly once. Pool binary scores for screening while retaining each score's request context. Those scores are context-dependent; pooling is an approximation to assess with batching ablations. Keep final choice in one request. If a leaf or the choice shortlist cannot fit, stop that configuration and document the case instead of silently truncating evidence or dividing a choice distribution across calls.

For isolated benchmark timing, start with four requests in flight within one query and process queries sequentially. For the server, apply both a per-query limit and one process-wide limit over all upstream requests. Bound admitted searches and queue length; reject overload with 429 rather than allowing requests to accumulate without limit. Maintain the stage barrier before expansion. A deadline includes queueing, retries, HTTP calls, and ranking. Propagate client cancellation and release capacity even when requests fail.

Per-stage candidate limits, per-query call/token budgets, and a maximum result count are server-owned policy. If a request cannot complete within its budget, return a declared failure; do not silently drop candidates mid-stage. Cost estimates require a verified token-count method and current prices. Provider billing controls should backstop an application spending cap, because an in-flight timed-out call can still incur charges.

Start with one application process so its global limit is actually global. Multiple workers or replicas require partitioned quotas or a shared limiter before they are enabled. Do not infer production throughput from sequential benchmark timing; measure concurrent searches, provider throttling, and tail latency separately. [FastAPI worker model](https://fastapi.tiangolo.com/deployment/server-workers/)

Actual latency depends on request count, token volume, concurrency, quotas, and retries as well as tree depth. Record p50/p95 latency, total billed tokens, API cost per query, request counts, and candidate counts per stage. Report missing cost data as unknown, not zero. Cached-response replay is useful for debugging, but is excluded from live timing claims; a cache is not needed in the first implementation.

## Benchmark preparation

**MultiDoc2Dial.** Use the original upstream data and its structure-based segmentation. Preserve a mapping from source document/span identifiers to normalized page/passages; only merge split pages according to the documented preprocessing rule. Check the expected corpus counts before scoring. Inspect and port the necessary preprocessing logic instead of installing the archived project's full training environment. [Upstream preprocessing entry point](https://github.com/IBM/multidoc2dial/blob/main/scripts/run_data_preprocessing.sh)

The pinned source audit and implemented adapter match all corpus counts and resolve all official eligible targets (21,451 training, 4,201 validation). Target eligibility follows the official loader: a user turn followed immediately by an agent turn other than `respond_no_solution`. Grounding comes from that target's references and is kept outside retrieval inputs. Passage ordinals follow source traversal and the upstream adjacent section/title grouping; original span mappings are exported separately. Unlike the upstream rendered passage strings, the store keeps exact raw document slices, with titles/headings in metadata. The source archive/checksums, source terms, and this deviation are recorded in [the snapshot record](docs/references/multidoc2dial-snapshot.json). Navigation currently uses the project's relevance instructions rather than the paper's exact prompt wording; this is another declared deviation.

For the small pilot, select 12 complete training dialogues for prompt/configuration development and 40 complete validation dialogues for evaluation using seed `20261103`. Save the actual IDs, not just the seed. Search the full corpus for every turn. Process turns chronologically, with separate recent-page state for each dialogue and each configuration. Include only utterances available before the target response; neither that response nor its evidence labels enter retrieval. Preserve earlier observed conversation text as the benchmark defines it.

For the reference conversation policy, list recent page IDs in page-stage context and union their passages with the selected pages before leaf scoring, deduplicating by passage ID. After retrieval, move the winning passage's page to the front of the distinct recent-page list. Reset it at each dialogue boundary. Reference details remain in [Appendix B.2](https://arxiv.org/html/2610.35868v1#A2.SS2).

After the pilot, proceed to the search service when the architectural tests and error analysis are satisfactory. Full validation is optional if a closer paper comparison would resolve a concrete uncertainty. Do not tune on the 40 pilot evaluation dialogues and subsequently describe the full validation score as untouched held-out evaluation; disclose any inspection and tuning.

**SciFact, M7.** SciFact supplies a flat corpus of abstracts rather than a topic hierarchy. This experiment tests a constructed hierarchy and its pruning losses; increased difficulty relative to MultiDoc2Dial is not established. Download/preparation, full-corpus BM25/E5 baselines, the browser configuration, and all 300 frozen Jev test claims are complete. Published references and comparison limits are recorded in [the SciFact evaluation notes](docs/references/scifact-evaluation.md); see [the M7 report](docs/reports/m7-scifact-2026-11-11.md) for measured quality, pruning, timing, and costs.

Use the full BEIR corpus throughout. Select 50 query IDs from its training qrels for development; use all 300 test queries for final evaluation, after freezing the tree and prompts. A ten-query training smoke run can establish cost first. Keep claim text as the query and define relevance as evidence useful for assessing the claim, whether supporting or contradicting it. Neither citation IDs nor evidence labels enter routing.

Construct an offline tree from the corpus alone:

1. Encode titles and abstract text with a pinned revision of `intfloat/e5-base-v2`, using normalized vectors, its `query:` prefix for clustering, and its documented 512-token input limit. Record truncation counts. This is offline feature extraction; online navigation still uses Jev. [E5 model card](https://huggingface.co/intfloat/e5-base-v2)
2. Apply seeded k-means with an initial 50 clusters. Persist assignments and cluster IDs; repeated queries never rebuild the tree. Each abstract has one parent.
3. Initially describe a cluster with five distinct member titles nearest its centroid and five farthest from it, ordered deterministically and deduplicated; use all available titles for a smaller cluster. This extractive description avoids an additional generative-model dependency. It is a deliberate experimental choice whose coverage must be evaluated.
4. Begin by keeping ten clusters, then score all abstracts beneath them and return twenty. On development data only, compare cluster budgets 5/10/20 with a flat all-abstract scoring control. Freeze the selected budget before test evaluation.

If descriptions consistently miss a cluster's less typical evidence, record that finding before adding generated summaries or a deeper tree. SciFact does not reproduce a published DecisionRAG result; it tests the design on a new retrieval task.

## Evaluation and completion criteria

Use identical corpus, query IDs, evidence units, and permitted query context across methods. Begin with BM25 and DecisionRAG, with/without choice. Add E5 exact dense retrieval as the second baseline; evaluate it independently, without injecting its candidates into DecisionRAG. Use E5's retrieval prefixes (`query:` / `passage:`) for that baseline and record input truncation. This compact baseline is not the paper's 8B dense-plus-reranker comparison.

For each query with gold evidence set `G` and returned top-k IDs `R_k`, calculate `Recall@k = |G ∩ R_k| / |G|` and `Hit@k = 1[|G ∩ R_k| > 0]`. Report macro averages at 1/5/10 and SciFact nDCG@10 using BEIR qrels. Validate nDCG against a trusted evaluator. Queries without qrels have undefined relevance metrics and a separately reported count. Failed retrievals stay in the attempted-query denominator with zero retrieved hits, plus a failure-rate report.

For every pruning stage, measure the fraction of gold evidence still reachable and record the first stage that drops it. Compare flat and hierarchical scoring on a fixed development subset to diagnose routing loss. Diagnostic oracle routing may use gold labels only in a separately named evaluation; it must never supply production candidates or headline scores.

Use paired bootstrap intervals by dialogue for MultiDoc2Dial and by query for SciFact. Separate exact-ID evaluation from any later duplicate-text analysis. A lower score is a result to investigate, not a reason to modify held-out labels.

The initial architecture check is complete when:

- Deterministic tests pass and the live adapter contract is verified.
- Dataset validation proves all qrels resolve and preparation matches the selected source versions.
- A frozen manifest can reproduce a saved ranking's metrics.
- The small report contains a BM25 comparison, a choice on/off check, pruning diagnostics, latency/cost, and every failed query.
- MultiDoc2Dial deviations are disclosed; broader batching and SciFact experiments can follow the first service.

A quality win is a separate hypothesis: improve on the baselines within a measured latency/cost budget. Do not make matching the paper's exact scores or sub-second timing a software-correctness requirement.

The first useful server is complete when the same tested core is reachable through the authenticated API, a corpus survives restart, a newly published revision becomes searchable without mixing revisions, and ingest/update failures leave the current corpus usable. Tests must also show that unauthorized/invalid requests trigger no model calls, concurrent traffic respects global limits, cancellation releases capacity, and provider failures produce explicit errors. Demonstrate an ingest → search → update → search → restart → search sequence with source-correct results. Select numeric latency, concurrency, and freshness targets with the user before claiming capacity for a production workload.

## Implementation sequence and red/green checks

| Milestone | First failing check | Minimal implementation and exit condition |
| --- | --- | --- |
| 1. Data, snapshots, and metrics | A known fixture retains exact evidence IDs after storage/reload; a failed revision build cannot replace the active corpus; metric values match hand calculations. | Canonical records, normalized importer, SQLite snapshot reader/builder, metric functions, and a manifest. |
| 2. OpenRouter adapter | Mocked responses arrive in shuffled order, omit an answer, or contain invalid probabilities; retry behavior is bounded. | Async Decisions client; synthetic live contract check separately marked and disabled by default. |
| 3. Navigator | A fake judge makes a relevant leaf's parent lose; verify that leaf is never scored and global budgets hold. | Shared-state construction, batching, deterministic selection, explicit ranks, and stage traces. |
| 4. Small architecture check | Two dialogues cannot share recent pages; no current gold response enters a request; choice reorders only its shortlist; failed queries remain in the report. | MultiDoc2Dial adapter, BM25 comparison, and 12/40-dialogue pilot using the shared core. No full reproduction gate. |
| 5. Search API | Unauthorized input makes no model calls; HTTP and direct core calls agree under a fake judge; concurrent searches obey one global limit. | FastAPI search and health endpoints, authentication, limits/deadlines, and lifecycle management. |
| 6. Server operation | In-flight searches remain on one revision during activation; update/restart preserves new contents; failure and cancellation release resources. | Operator ingestion/publication, Docker packaging with the MIT license, persistent volume, and an ingest/search/update/restart acceptance test on one Linux server. |
| 7. Flat-corpus experiment | Every SciFact abstract belongs to exactly one cluster; test labels cannot influence descriptions or cluster selection. | SciFact download/preparation, E5 clustering, prompts and qrels, matched BM25/dense baselines, and flat-versus-tree comparison. |

Also test empty corpora, `k` larger than the available frontier, tied scores, a single result, request-boundary candidates, overflow, and changing model IDs mid-run. Test behavioral invariants, not implementation details. Each code increment starts red and becomes green before expanding scope.

Proposed package: `decisionrag/` with `data.py`, `store.py`, `ingest.py`, `judge.py`, `retrieve.py`, `evaluate.py`, `cli.py`, and `service.py`; add `hierarchy.py` for constructed hierarchies. Keep dataset-specific decisions in adapters/configuration. Use `pytest`, an asynchronous HTTP client, FastAPI, and an ASGI server as needed; install model/clustering dependencies only for their milestone. Pin exact tested package versions and model revisions during implementation rather than inventing pins in this design.

## Risks, open decisions, and scope

- **Reproduction:** Exact source snapshots, preprocessing mappings, and request packing must be checked against the paper. No author-maintained DecisionRAG implementation or checkpoint was verified during this research.
- **Hierarchy:** Small, poorly described topics and misplaced abstracts cause permanent recall loss. Measure stage survival and the flat control before increasing model complexity.
- **API:** OpenRouter's Decisions API is under an alpha path. Confirm live limits, token accounting, model identity, and account quotas in milestone 2.
- **Budget:** Use explicit per-study allowances and estimate cost from development before larger runs. M7's first-30 pilot used its original USD 5 allowance; the user approved an additional USD 23 on 2026-11-12 for the remaining frozen claims, tracked with a separate phase baseline/ledger. See [the M7 report](docs/reports/m7-scifact-2026-11-11.md). Production quotas and latency targets remain open.
- **Security:** Relevant OWASP Top 10 risks include broken access control, authentication failures, supply-chain failures, injection, cryptographic failures, and security logging failures. Authenticate before corpus access or inference. Pin and inspect dependencies with safe-chain, parse data without executing bundled scripts, constrain archive extraction to its data directory, use parameterized SQL and HTTPS, keep API keys outside files/logs, and avoid logging query bodies. Treat corpus content as untrusted data rather than instructions. [OWASP Top 10](https://top10.owasp.org/2025/)
- **Access boundary:** The application credential grants access to the entire shared corpus. Restrict corpus files, ingestion commands, credentials, and detailed traces to the operator. User accounts, tenant isolation, and per-document permissions are outside the confirmed first-version scope.
- **Capacity and freshness:** The final corpus, traffic volume, and update frequency remain unknown. The single-process, local-snapshot proposal must be measured against the chosen workload before making production capacity claims. Docker on one Linux server is confirmed.

The target deliverable includes MIT-licensed source, the search API, ingestion/publication workflow, durable storage, Docker packaging, and operating instructions for one Linux server. Hosting-provider provisioning and actual deployment require the target host details and a concrete deployment request. Answer generation, judge fine-tuning, mixed-depth trees, hybrid retrieval, arbitrary-format upload, and distributed infrastructure remain deferred. Full paper reproduction and Natural Questions/DAPR are optional validation work, not the product endpoint.
