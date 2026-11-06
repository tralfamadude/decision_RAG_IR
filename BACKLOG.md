# Backlog

Updated: 2026-11-05. Target: a runnable server-side search engine. See [DESIGN.md](DESIGN.md) for proposed contracts and acceptance checks. Benchmarks validate the same core used by the service.

## Decisions

- [x] Use a small benchmark to verify architectural fidelity; full paper reproduction is optional.
- [x] Make server-side search the end deliverable: query API, ingestion, persistent hierarchy, and operations.
- [x] Use Jev through OpenRouter.
- [x] Confirm the service's access boundary: one trusted application searching a shared corpus.
- [x] Select deployment: Docker container on one Linux server.
- [x] License the open-source implementation under MIT; copyright holder: Paul Baclace.
- [ ] When the production corpus is chosen, establish formats, size, update frequency, query concurrency, and latency targets. Corpus selection is intentionally deferred and does not block the initial architecture or benchmark.
- [ ] Resolve the proposed second dataset: BEIR SciFact (recommended small flat corpus) or Natural Questions/DAPR (larger paper comparison).
- [ ] Before live evaluation, set a spending cap and verify account access, model identity, quotas, and request/token limits.

## Implementation order

- All 67 offline tests pass in `decision_RAG_IR` inside the sandbox, including 15 M3 navigator tests. M2's live binary/choice contract checks passed on 2026-11-05 under an approved USD 0.01 threshold, with reported cost USD 0.000033684. M3 used only fake judges and mocked HTTP. Next: M4 dialogue isolation, choice reranking, dataset preparation, and the BM25 comparison.
- [x] M1: Red/green tests for canonical data, evidence mapping, SQLite snapshot publication/reload, manifests, and evaluation metrics.
- [x] M2 offline: Red/green tests for OpenRouter Decisions serialization, typed response validation, bounded retries/deadlines, cancellation, model identity, and safe credential loading. Provide `.env.example` and an opt-in synthetic contract command.
- [x] M2 live: Synthetic binary and choice requests passed with `typesafe/jev-1.13-20260917` through TypeSafe, including response IDs and usage/cost reporting. Local report: `runs/m2-contract-2026-11-05/report.json`. Production quotas and effective request/token limits remain unverified.
- [x] M3: Red/green tests for batch coverage, global budgets, pruning, context identity, and result ranks; implement binary navigation with bounded workers, complete stage preflight, source-preserving results, and protected stage traces. Choice reranking remains in M4.
- [ ] M4: Verify dialogue isolation, history boundaries, recent-page state, and choice reranking; validate MultiDoc2Dial preparation and run the small BM25 comparison.
- [ ] M5: Red/green tests for authenticated search/health endpoints, core/API equivalence, process-wide upstream limits, deadlines, and cancellation; implement the HTTP service.
- [ ] M6: Verify ingestion/publication while serving, revision consistency, update/delete visibility, and restart persistence; provide Docker packaging and operating instructions for one Linux server.
- [ ] Include `LICENSE` in source/image artifacts and set package metadata to MIT; retain third-party notices and exclude credentials, downloaded corpora, and private traces from releases.
- [ ] M7: If SciFact is selected, build and audit the offline hierarchy; add E5 dense comparison and evaluate tree versus flat scoring.
- [ ] Demonstrate the complete ingest → search → update → search → restart → search acceptance flow.
- [ ] Measure concurrent traffic at the agreed capacity/freshness/latency targets and document the observed limits.

## Evidence still needed

- [x] Verify the `.env` OpenRouter key authenticates: `GET /api/v1/key` returned HTTP 200 on 2026-11-05; expiry 2027-03-30 and a configured key spending limit were reported. This does not establish Jev inference access or available credits.
- [ ] Pin original dataset revisions, checksums, and applicable source terms.
- [ ] Verify the exact MultiDoc2Dial page merging and passage segmentation against reference counts and source IDs.
- [ ] Cross-check nDCG numerically with a trusted evaluator before benchmark reporting. M1 uses hand-calculated binary/graded fixtures and the linear-gain convention checked against NIST `trec_eval`.
- [x] Document M3's serialized UTF-8 byte ceiling and its limitations: full request envelopes are measured exactly, but byte fit is not verified token fit. Oversized candidates fail without truncation.
- [ ] Establish a compatible Jev token counter or provider count facility and measure effective request limits before larger live runs. Production packing values are not selected yet.
- [ ] Confirm whether OpenRouter exposes the upstream extended-context capability; the initial design does not depend on it.
- [x] Inspect the project's conda environment and safe-chain wrappers before installing dependencies.
- [x] Rename the obsolete conda environment to `decision_RAG_IR`, preserving Python 3.12.16; verify the old environment directory is gone.
- [x] Confirm the execution split: Safe Chain dependency installs outside the sandbox and activated project Python tests inside it. The user clarified that the Safe Chain container requirement concerns the application Docker container, not Codex's sandbox.
- [ ] Restore permitted Docker daemon access for container validation. Current session receives permission denied for `/Users/peb/.docker/run/docker.sock`.
- [x] Confirm the local versioned paper file exists as `2610.35868v1.pdf` (provided in the workspace after the earlier download failure).

## Deferred

Full paper reproduction, Natural Questions/DAPR at scale, generated cluster descriptions, answer generation, trained judges, hybrid retrieval, arbitrary-format upload, and distributed deployment. The server/API is part of the main plan.
