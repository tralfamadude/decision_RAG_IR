# Backlog

Updated: 2026-11-10. Target: a runnable server-side search engine. See [DESIGN.md](DESIGN.md) for contracts and acceptance checks. Benchmarks validate the same core used by the service.

## Decisions

- [x] Use a small benchmark to verify architectural fidelity; full paper reproduction is optional.
- [x] Make server-side search the end deliverable: query API, ingestion, persistent hierarchy, and operations.
- [x] Use Jev through OpenRouter.
- [x] Confirm the service's access boundary: one trusted application searching a shared corpus.
- [x] Select deployment: Docker container on one Linux server.
- [x] License the open-source implementation under MIT; copyright holder: Paul Baclace.
- [ ] When the production corpus is chosen, establish formats, size, update frequency, query concurrency, and latency targets. Corpus selection is intentionally deferred and does not block the initial architecture or benchmark.
- [ ] Resolve the proposed second dataset: BEIR SciFact (recommended small flat corpus) or Natural Questions/DAPR (larger paper comparison).
- [x] Set explicit M4 live spending caps, verify account/model access, and measure observed request fit. Production quotas and general request/token limits remain open.
- [x] Record the additional USD 3 allowance approved on 2026-11-10 for this and subsequent work, extending the prior USD 4 allowance to USD 7 total. Last reconciled accounted spend is USD 3.803452716 as of 2026-11-08; reconcile again before another paid run. Retry verification uses mocks and consumes none of the allowance.

## Implementation order

- M1–M6 are implemented. M6 adds the full-snapshot operator ingestion CLI, MIT source/wheel packaging, and non-root Docker release/test targets with protected installs. The 142-test suite passes on the host (two container-only skips) and Linux/arm64 image (three optional tensor-only skips); container acceptance uses real HTTP/process restarts, a mock provider, and no external networking. A new release container also reopened an updated persistent corpus through a read-only mount. No M5/M6 API charges or external deployment occurred. Next: public-preview README/CI/history review, followed by the user's fresh-session [clean-checkout sequence](docs/CLEAN_CHECKOUT.md). The TLS origin, token limits, remote host/proxy validation, and production capacity remain open. M4 results and the historical USD 3.803452716 checkpoint remain in `docs/reports/m4-recovery-and-baselines-2026-11-08.md`.
- [x] M1: Red/green tests for canonical data, evidence mapping, SQLite snapshot publication/reload, manifests, and evaluation metrics.
- [x] M2 offline: Red/green tests for OpenRouter Decisions serialization, typed response validation, bounded retries/deadlines, cancellation, model identity, and safe credential loading. Provide `.env.example` and an opt-in synthetic contract command.
- [x] M2 live: Synthetic binary and choice requests passed with `typesafe/jev-1.13-20260917` through TypeSafe, including response IDs and usage/cost reporting. Local report: `runs/m2-contract-2026-11-05/report.json`. Production quotas and effective request/token limits remain unverified.
- [x] M3: Red/green tests for batch coverage, global budgets, pruning, context identity, and result ranks; implement binary navigation with bounded workers, complete stage preflight, source-preserving results, and protected stage traces. Choice reranking remains in M4.
- [x] M4 offline: Verify dialogue isolation, six-turn boundaries, conditional center routing, distinct two-page memory, failure-safe memory updates, and single-request choice reranking with separate scores/provenance.
- [x] M4 preparation/BM25: Pin and validate MultiDoc2Dial source snapshots, original span mappings, reference counts and target filtering; freeze 12/40 complete-dialogue samples and run BM25 over the full corpus. Local artifacts: `runs/m4-bm25-final-2026-11-06/`.
- [x] M4 live smoke: Run ten frozen training queries in each configuration under the approved USD 0.10 threshold. Preserve the TLS-interrupted attempt, recover the final query with reconstructed retrieval memory, confirm accounted spend below the threshold, and document the exploratory results.
- [x] M4 full live comparison: Complete the frozen 70/255-query binary/choice pilot against matching BM25 query IDs within the approved USD 4 allowance. Preserve development failures/charges separately, freeze the corrected choice ceiling before validation, and report failures, pruning, timing/cost, deviations, and paired dialogue-level intervals. Local artifacts: `runs/m4-full-v2-2026-11-06/`.
- [x] Recover all 38 originally transport-failed entries using exact cached judgments and original page memory, without changing the original report or subsequent contexts. Report first successful recovery results separately and account for all retry work.
- [x] Add an untuned E5-base-v2 baseline on the exact frozen corpus/query IDs, using pinned local safetensors, standard pooling/cosine scoring, explicit truncation counts, and paired dialogue intervals. Verify Precision@1/5/10, MRR@20, MAP, recall, and nDCG with NIST's evaluator.
- [x] M5: Red/green tests for authenticated search/health endpoints, core/API equivalence, process-wide upstream limits including retries, body/search deadlines, caller cancellation/disconnect, and drain/cancel shutdown. Implement the HTTP service, secret-free operator config example, separate application credential, and UTC/sanitized/rate-bounded logging.
- [x] M6: Verify ingestion/publication while serving, revision consistency, update/delete visibility, and restart persistence; provide Docker packaging and operating instructions for one Linux server. See [acceptance evidence](docs/reports/m6-operation-2026-11-10.md). Linux/arm64 container validation is complete; deployment/proxy configuration on an external host remains untested.
- [x] Include `LICENSE` in source/wheel/image artifacts and set package metadata to MIT; retain third-party notices and exclude credentials, downloaded corpora, and private traces from built release artifacts. A full repository/history/hosted-artifact review remains below.
- [ ] M7: If SciFact is selected, build and audit the offline hierarchy; add E5 dense comparison and evaluate tree versus flat scoring.
- [x] Demonstrate the complete ingest → search → update → search → restart → search acceptance flow with exact source IDs/text through real HTTP and installed-package processes in the Linux test image, using a mock provider. Separate release-container checks verify persistent read-only mount/reopen behavior.
- [ ] Measure concurrent traffic at the agreed capacity/freshness/latency targets and document the observed limits.

## First public preview

- [x] Add a same-origin browser search page with authenticated corpus discovery, application-key entry, query/result-count controls, cancellation, exact passages, and source/revision details. Service and packaged-asset tests pass; the user confirmed [all manual browser checks](docs/BROWSER_CHECK.md), including cancellation. Do not launch/control Chrome during this session.

Recommended release scope: M6 is complete; finish the items below so a new contributor can try the service from a clean checkout. The [test sequence](docs/CLEAN_CHECKOUT.md) is prepared for the user's restarted session once the relevant changes are committed and available to clone. This is a public preview, with production limitations stated explicitly. M7, stronger retrieval comparisons, production workload targets, and complete TLS root-cause isolation need not block the preview; they remain open before the corresponding quality or production-reliability claims. Changing repository visibility is a separate user-authorized action.

- [ ] Revise `README.md` to describe the project, its relationship to the paper, what it retrieves/returns, implemented features, current status, and limitations. Explain the MIT project license and separately licensed research/data/model assets. Include a brief benchmark summary with links and sample-specific caveats.
- [ ] Add a tested README quickstart: prerequisites and Python environment, Safe Chain dependency installation, credential/configuration examples, ingestion of a small redistributable synthetic corpus, server startup, authenticated search with expected output, and offline test commands. Clearly distinguish free local setup/tests from paid OpenRouter/Jev calls; explain that users supply their own account and separate application credential. Link detailed maintenance instructions in `OPERATIONS.md` and give basic contribution/issue-reporting guidance.
- [ ] Verify the documented quickstart from a clean checkout without this workspace's `.env`, corpora, ignored run artifacts, or optional E5 weights. Complete M6's ingest → search → update → search → restart → search acceptance flow, including revision isolation and failed-publication safety.
- [ ] Review tracked files and reachable Git history for credentials, private data, and unintended local artifacts before publication; review any hosted Actions logs/artifacts if present. Current ignore rules are not a history audit. Verify source/image contents, MIT package metadata, and third-party notices under the existing packaging task. Flag any OWASP secret/information-disclosure or supply-chain findings before release.
- [ ] Add an automated offline test check for a clean environment so contributors can reproduce the test result without API keys or paid calls.

## Evidence still needed

- [x] Verify the `.env` OpenRouter key authenticates: `GET /api/v1/key` returned HTTP 200 on 2026-11-05; expiry 2027-03-30 and a configured key spending limit were reported. This does not establish Jev inference access or available credits.
- [x] Pin MultiDoc2Dial archive checksum, upstream preprocessing commit, official loader revision, and Apache-2.0 source terms in `docs/references/multidoc2dial-snapshot.json`; retain the upstream license. Other datasets remain deferred.
- [x] Verify MultiDoc2Dial merging and grouping: 488 documents → 413 pages → 4,110 passages; validate all 35,659 original span slices and mappings, plus 21,451 training/4,201 validation qrels. Exact raw passage slices replace upstream whitespace-normalized, heading-prefixed strings; record this deliberate text representation deviation.
- [x] Cross-check Recall and linear-gain nDCG at 1/5/10 against checksum-pinned NIST `trec_eval` v10.0 for all 325 queries in each of three methods plus a graded/failed-query fixture; values match the evaluator's four-decimal output. Local audit: `runs/m4-full-v2-2026-11-06/metric-verification/`.
- [x] Instrument adapter attempts with sanitized exception chains, SSL codes, UTC/timing/bytes, and transport phases; retain cancelled sibling/retry-wait attempts. Red/green coverage passes, and a 300-request training replay reproduced `SSLV3_ALERT_BAD_RECORD_MAC` during response-header reads on a reused connection.
- [x] Verify retry recovery for raw and HTTPX-wrapped `SSLV3_ALERT_BAD_RECORD_MAC` errors, service-level recovery, unchanged retry payloads, unknown failed-attempt billing, and the default three-attempt bound. Existing service/adapter behavior requires no production-code change; historical one-attempt benchmark/probe settings remain explicit.
- [ ] Resolve the underlying cause of the live transport failures before production. The diagnostic probe observed 0/100 sequential-pooled, 1/100 concurrent-pooled, and 0/100 concurrent-fresh failures; one TLS-alert event cannot establish a pooling defect or Jev availability. See `docs/reports/transport-diagnostics-2026-11-06.md` for evidence and follow-up conditions.
- [ ] Before stronger performance claims, compare a fine-tuned DPR or dense-plus-reranker baseline on the same frozen sample, or budget a full validation reproduction. The E5 result establishes performance against one general-purpose dense configuration, not all known IR systems.
- [x] Document M3's serialized UTF-8 byte ceiling and its limitations: full request envelopes are measured exactly, but byte fit is not verified token fit. Oversized candidates fail without truncation.
- [ ] Establish a compatible Jev token counter or provider count facility and measure effective request limits before larger live runs. Production packing values are not selected yet.
- [x] Verify that the pinned OpenRouter model accepts the training shortlist that exceeded the original byte policy: 105,172 bytes and 25,765 input tokens accepted intact. This establishes that request's fit, not the gateway's maximum context or support for upstream-specific headers.
- [x] Inspect the project's conda environment and safe-chain wrappers before installing dependencies.
- [x] Rename the obsolete conda environment to `decision_RAG_IR`, preserving Python 3.12.16; verify the old environment directory is gone.
- [x] Confirm the execution split: Safe Chain dependency installs outside the sandbox and activated project Python tests inside it. The user clarified that the Safe Chain container requirement concerns the application Docker container, not Codex's sandbox.
- [x] Restore permitted Docker daemon access for container validation: approved escalation on 2026-11-10 reached Linux/aarch64 Docker 29.9.2. Regular sandbox access to the socket remains restricted; no permission-boundary bypass is used.
- [x] Confirm the local versioned paper file exists as `2610.35868v1.pdf` (provided in the workspace after the earlier download failure).

## Deferred

Full paper reproduction, Natural Questions/DAPR at scale, generated cluster descriptions, answer generation, trained judges, hybrid retrieval, arbitrary-format upload, and distributed deployment. The server/API is part of the main plan.
