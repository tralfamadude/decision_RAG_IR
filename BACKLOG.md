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

- M1's 23 tests in `tests/test_store.py`, `tests/test_ingest.py`, and `tests/test_evaluate.py` passed after an initial red run failed to import the missing implementation. Host Python runs in `decision_RAG_IR` through Safe Chain. Next: M2's mocked provider contract, followed by a separately budgeted live check.
- [x] M1: Red/green tests for canonical data, evidence mapping, SQLite snapshot publication/reload, manifests, and evaluation metrics.
- [ ] M2: Red/green tests for OpenRouter Decisions serialization, typed response validation, and bounded retries; then a synthetic live contract check.
- [ ] M3: Red/green tests for batch coverage, global budgets, pruning, context identity, and result ranks; implement the navigator.
- [ ] M4: Verify dialogue isolation, history boundaries, recent-page state, and choice reranking; validate MultiDoc2Dial preparation and run the small BM25 comparison.
- [ ] M5: Red/green tests for authenticated search/health endpoints, core/API equivalence, process-wide upstream limits, deadlines, and cancellation; implement the HTTP service.
- [ ] M6: Verify ingestion/publication while serving, revision consistency, update/delete visibility, and restart persistence; provide Docker packaging and operating instructions for one Linux server.
- [ ] Include `LICENSE` in source/image artifacts and set package metadata to MIT; retain third-party notices and exclude credentials, downloaded corpora, and private traces from releases.
- [ ] M7: If SciFact is selected, build and audit the offline hierarchy; add E5 dense comparison and evaluate tree versus flat scoring.
- [ ] Demonstrate the complete ingest → search → update → search → restart → search acceptance flow.
- [ ] Measure concurrent traffic at the agreed capacity/freshness/latency targets and document the observed limits.

## Evidence still needed

- [ ] Pin original dataset revisions, checksums, and applicable source terms.
- [ ] Verify the exact MultiDoc2Dial page merging and passage segmentation against reference counts and source IDs.
- [ ] Cross-check nDCG numerically with a trusted evaluator before benchmark reporting. M1 uses hand-calculated binary/graded fixtures and the linear-gain convention checked against NIST `trec_eval`.
- [ ] Establish a compatible Jev token counter or document the limitations of conservative request packing.
- [ ] Confirm whether OpenRouter exposes the upstream extended-context capability; the initial design does not depend on it.
- [x] Inspect the project's conda environment and safe-chain wrappers before installing dependencies.
- [x] Rename the obsolete conda environment to `decision_RAG_IR`, preserving Python 3.12.16; verify the old environment directory is gone.
- [x] Run the tests through Safe Chain's Python wrapper with approved sandbox escalation for its local proxy listener. Sandboxed execution still returns `listen EPERM` on `127.0.0.1`; use the normal approval mechanism, not a wrapper bypass.
- [ ] Restore permitted Docker daemon access for container validation. Current session receives permission denied for `/Users/peb/.docker/run/docker.sock`.
- [x] Confirm the local versioned paper file exists as `2610.35868v1.pdf` (provided in the workspace after the earlier download failure).

## Deferred

Full paper reproduction, Natural Questions/DAPR at scale, generated cluster descriptions, answer generation, trained judges, hybrid retrieval, arbitrary-format upload, and distributed deployment. The server/API is part of the main plan.
