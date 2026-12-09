# decision_RAG_IR

[Quickstart](#quickstart) · [API](#using-the-api) · [Retrieval results](#retrieval-results)

## The paper and the retrieval method

[**Retriever-Free Retrieval: Navigating Documents with Decision Models**](https://arxiv.org/abs/2610.35868v1), by Chao Wan, Paul Jünger, Beixi Du, Bodong Liu, Navaneetha Krishnan, and Kilian Q. Weinberger (2026), introduces DecisionRAG. It uses decision probabilities to navigate a corpus tree, avoiding generated navigation text and the need for a conventional first-stage retriever. Recall performance is better than RAG, BM25, or combinations of both.  

**Requires Jev via OpenRouter, using your own OpenRouter account and API key.** This independent Python implementation of **DecisionRAG** searches a document hierarchy and returns ranked original passages with source details. Use the included browser page or its authenticated HTTP API.

The paper reports **more accurate retrieval and faster queries than the tested dense-retrieval + Qwen3-Reranker-8B pipeline**: a **13.8 percentage-point Recall@1 gain on MultiDoc2Dial**, and median retrieval times of **0.68–1.76 seconds**, versus **3.3–14.3 seconds** for that baseline across four datasets. These are the authors' measurements under their serving configurations; see [Tables 2 and 5](https://arxiv.org/html/2610.35868v1#S5). This implementation's pilot results appear below.

The method works from broad descriptions down to evidence:

1. Put the query and candidate descriptions into a shared context. Ask the decision model whether each candidate is relevant.
2. Keep the highest-scoring branches within a configured budget and expand their children. Pruned branches are never revisited during that search.
3. Score the original passages beneath the retained branches and form a ranked shortlist.
4. Optionally rerank the shortlist with one multiple-choice judgment. Binary relevance probabilities and competing choice probabilities remain separate.

See [the paper's method](https://arxiv.org/html/2610.35868v1#S3) for the research formulation. This repository implements binary navigation, optional choice reranking, and bounded request batching. Its MultiDoc2Dial benchmark also implements dialogue history and recent-page memory; the HTTP service handles each query independently.

### Retrieval walkthrough

Branch selection below is illustrative. The tiny quickstart policy retains both demo documents; deeper hierarchies repeat branch screening before reaching passages.

```mermaid
flowchart TD
    Q[User query] --> B[Jev judges branch descriptions in shared context]
    B --> K[Keep branches within the configured budget]
    B -. prune .-> X[Remaining branches are not expanded]
    K --> P[Jev judges original passages under retained branches]
    P --> S[Binary shortlist]
    S -->|choice enabled| C[One multiple-choice reranking request]
    S -->|choice disabled| R[Ranked original passages and source details]
    C --> R
```

## What the code provides

- **Browser search and HTTP API:** select a corpus, search, cancel a request, and inspect exact passage text and source details. Results can supply evidence to a separate answer-generation application.
- **Operator ingestion:** import normalized JSONL documents into a document → passage tree. Dataset adapters can supply deeper hierarchies. The normal search path needs no vector database or embedding model.
- **Persistent corpus revisions:** publish a new SQLite snapshot atomically. New searches see updates/deletions while existing searches finish against their captured revision; restarting preserves the active corpus.
- **Service controls:** separate application/upstream credentials, corpus allowlists, bounded requests/concurrency, deadlines, retries, and graceful shutdown.
- **Research tooling:** MultiDoc2Dial preparation, BM25 and optional E5 baselines, source-preserving traces, and metrics checked against NIST's `trec_eval`.
- **Docker packaging:** one non-root service process, a persistent read-only corpus mount, and pinned dependencies installed through Safe Chain during the image build.

### System architecture

The application key authenticates the browser/API client. The OpenRouter key remains on the server. Benchmark queries use the same retrieval core; relevance labels enter evaluation separately.

```mermaid
flowchart LR
    Browser[Browser or API client] <-->|application key| API[Authenticated search API]
    API <--> Core[Shared retrieval core]
    Publisher[Operator ingestion CLI] --> Store[Immutable SQLite corpus revisions]
    Store --> Core
    Core <-->|bounded requests and judgments| Jev[OpenRouter and Jev]
    Benchmark[Benchmark queries] --> Core
    Core --> Evaluation[Retrieval evaluation]
    Labels[Separate relevance labels] --> Evaluation
```

## Quickstart

You need Git, Conda, and [Aikido Safe Chain](https://github.com/AikidoSec/safe-chain#installation). The tested Python version is **3.12.16**. Real searches require your own OpenRouter account with access to Jev. Using the free safe-chain is recommended as a standard practice to guard against supply chain attacks, but if you don't use it, remove the "aikido-" prefix from the python invocations below.

Installation, ingestion, and offline tests make no model calls. **Browser/API searches use your OpenRouter credits.**

### 1. Install and import the demo

```bash
git clone https://github.com/tralfamadude/decision_RAG_IR.git
cd decision_RAG_IR
```

While the repository is private, use a clone URL authenticated for your account. Create the project environment once; skip `conda create` if it already exists:

```bash
conda create -n decision_RAG_IR python=3.12.16 -y
conda activate decision_RAG_IR
aikido-python -m pip install -r requirements.txt setuptools==84.2.1
aikido-python -m pip install --no-build-isolation --no-deps .
decisionrag ingest --input examples/demo-v1.jsonl --corpus-root corpora --corpus-id demo
```

The synthetic demo needs no external dataset. Ingestion prints a JSON receipt with `corpus_id: "demo"`, a new `revision_id`, two documents, and five nodes. The ignored `corpora/` directory holds the published snapshot. **Importing this example corpus costs USD 0 in model API fees:** it uses local CPU/storage, without embeddings or Jev calls. Searches are billed at query time; no fixed per-demo-query price has been measured. The larger research pilot's recorded costs are listed below.

### 2. Configure credentials

Create local settings without overwriting existing files, then generate an application key if one is missing:

```bash
cp -n .env.example .env
cp -n service-config.example.json service-config.json
python - <<'PY'
import secrets
from dotenv import dotenv_values, set_key

if not dotenv_values(".env", interpolate=False).get("APP_API_KEY"):
    set_key(".env", "APP_API_KEY", secrets.token_urlsafe(32))
PY
chmod 600 .env
```

Edit `.env` and fill in `OPENROUTER_API_KEY` with your OpenRouter credential. The generated `APP_API_KEY` is a separate local credential used by the browser/API; it must have at least 32 characters and differ from the OpenRouter key. Both `.env` and `service-config.json` are ignored by Git. The example policy matches the demo's document → passage tree; its limits are illustrative, not measured production capacity.

### 3. Start and search

```bash
decisionrag-serve --config service-config.json --env-file .env
```

Open **http://127.0.0.1:9000/** in your browser:

1. Copy `APP_API_KEY` from your private `.env` into **Application key** and click **Load corpora**.
2. Select **demo**, enter **How do I replace my membership card?**, and request **3** passages.
3. Click **Search**. The demo returns three passages, including replacement instructions, with document/passage IDs, source locators, and revision details.

The page keeps the OpenRouter key on the server and does not save your application key in browser storage. **Cancel search** aborts an in-flight search; **Clear key** clears the page's credential, query, and results. Stop the server with Ctrl+C.

For a larger collection, follow the [normalized JSONL schema](OPERATIONS.md#data-preparation) and adjust its search policy. Each ingestion input is a **complete replacement**: include every document that should remain. For the demo only, ingest `examples/demo-v2.jsonl` to observe changed text, removed passages, and a new document without restarting the service.

For a scientific-search demo, [download and prepare SciFact](docs/SCIFACT.md), then start with `--config service-config.scifact.example.json`. It supplies 5,183 abstracts and constructs a topic hierarchy locally. The dataset and E5 weights are downloaded separately; preparation costs **USD 0 in model API fees**. The measured twenty-cluster development sample averaged about **USD 0.071/search** through Jev. Searches retrieve evidence, including contradictory evidence, without generating a claim verdict.

## Using the API

The browser uses the same endpoint available to other applications:

```http
POST /v1/search
Authorization: Bearer <APP_API_KEY>
Content-Type: application/json

{"corpus_id":"demo","query":"How do I replace my membership card?","top_k":3}
```

Responses contain `request_id`, `corpus_id`, `corpus_revision`, and ranked `results` with `document_id`, `passage_id`, `title`, `section_path`, exact `text`, and `source_locator`. The service returns explicit errors for failed searches. `GET /v1/corpora` lists permitted corpus IDs after authentication. `/health/live` and `/health/ready` provide local status without model calls.

See the [Python client example](OPERATIONS.md#running-the-m5-search-service) for an executable request, and [Docker operation](OPERATIONS.md#running-the-m6-container) for persistent mounts and HTTPS reverse-proxy guidance. The default host listener is loopback; public deployment needs HTTPS.

## Offline tests

From the activated project environment:

```bash
python -m pip check
python -m unittest discover -s tests -v
```

The suite currently discovers 167 tests. Two socket/process checks run in the Linux test image; five optional tensor/clustering tests skip when their dependencies are absent. Tests use synthetic credentials and mocked provider calls, with no real `.env` or model downloads.

With Docker available, run the installed-package acceptance checks, including real HTTP, updates, cancellation, and restart persistence:

```bash
docker build --target test -t decision-rag-ir:test .
docker run --rm --network none --read-only \
  --tmpfs /tmp:rw,noexec,nosuid,size=128m decision-rag-ir:test
```

The build downloads dependencies through Safe Chain; the test run has no external networking. Optional E5 weights/packages are unnecessary for the service or quickstart.

## Retrieval results

The local MultiDoc2Dial pilot searches all **4,110 passages** for **255 validation queries from 40 dialogues**. We independently checked its metric calculations with [NIST's `trec_eval` v10.0](https://github.com/usnistgov/trec_eval): MultiDoc2Dial supplies the test data, and `trec_eval` evaluates the saved rankings.

| Method | Recall@1 / Precision@1 | Recall@5 | Recall@10 | MRR@20 | nDCG@10 |
| --- | ---: | ---: | ---: | ---: | ---: |
| BM25 | 22.75% | 44.71% | 58.43% | 0.3339 | 0.3869 |
| E5-base-v2 | 25.49% | 58.82% | 70.59% | 0.3880 | 0.4611 |
| DecisionRAG binary, recovered entries | 48.24% | 78.04% | 85.10% | 0.6137 | 0.6696 |
| DecisionRAG with choice, recovered entries | 54.51% | 81.18% | 84.71% | 0.6631 | 0.7065 |

Recall@k measures how often the labeled gold passage appears among the top k results; MRR and nDCG reward finding it earlier. Each selected query has one positive passage label, so Precision@1 equals Recall@1. Recovered choice Precision@5/10 is **16.24% / 8.47%**; their ceilings are 20% / 10% with one positive label per query. MAP over the saved top-twenty rankings equals MRR@20 here.

**Evaluator verification:** Recall, Precision, reciprocal rank/MAP, and linear-gain nDCG matched `trec_eval` within its four-decimal output rounding across **13 audit runs**, including both splits, original/recovered methods, baselines, and a graded/failed-query fixture. Complete-qrels denominators retain failed/missing rankings as zero. This establishes agreement of metric calculations; the pilot size and protocol determine how broadly the retrieval-quality results apply.

The recovered rows fill transport-failed entries using the original pre-query memory. The original failure-inclusive Recall@1 was 44.71% for binary and 49.41% with choice. This is a subset pilot with declared representation/prompt/batching differences, not a full paper reproduction or a published-system leaderboard comparison. The benchmark includes conversational state; the stateless quickstart does not reproduce those scores. See [the recovery and baseline report](docs/reports/m4-recovery-and-baselines-2026-11-08.md) for original failures, precision/MRR/nDCG, cost, and comparison limits.

### Recorded corpus and query costs

| Work | Model API charges |
| --- | --- |
| Import the two-document quickstart corpus | **USD 0**; local processing only. |
| Prepare the 4,110-passage MultiDoc2Dial hierarchy | **USD 0**; local preprocessing, with no model-generated hierarchy. |
| Download/prepare SciFact's 5,183 abstracts and local E5 hierarchy/baselines | **USD 0**; local CPU processing. |
| Full pilot: 70 training + 255 validation queries, each run with binary and choice policies (650 query runs) | **USD 3.20** in known traced request costs. Failed/cancelled per-request billing was incomplete. |
| Broader pilot work, including development, transport diagnostics, and recovery | **USD 3.80** conservatively accounted; excludes the earlier separate USD 0.097 smoke run. |
| SciFact: frozen 30-claim Jev test pilot | **USD 2.13** in traced request charges. |
| SciFact: development, control, and test pilot combined | **USD 3.96** reconciled charges; **USD 3.99** including unresolved-charge reserves. |
| SciFact: all 300 Jev test claims | **USD 21.44** in traced request charges. |
| SciFact: complete M7 study, including development and controls | **USD 23.27** reconciled charges; **USD 23.43** including unresolved-charge reserves. |

These are historical measurements from November 2026, not a current price quote or a corpus-size-based ingestion fee. Local compute/hosting costs are separate. New search costs depend on request size, navigation/reranking policy, retries, and provider billing. See [pilot cost accounting](docs/reports/m4-pilot-2026-11-06.md#latency-calls-and-cost) and [recovery accounting](docs/reports/m4-recovery-and-baselines-2026-11-08.md#cost-artifacts-and-security).

### SciFact comparison

On all 300 BEIR SciFact test claims, the local BM25 and E5-base-v2 baselines reach **nDCG@10 of 0.66345 and 0.71943**. Published reference values are 0.665 for BM25 ([BEIR Table 2](https://arxiv.org/pdf/2104.08663)) and 0.71944 for E5 ([author model card](https://huggingface.co/intfloat/e5-base-v2/blob/main/README.md)). Recall/nDCG calculations were checked against NIST `trec_eval`.

SciFact supplies a flat corpus, so M7 tests a constructed hierarchy and its pruning losses. All **300 test claims** completed with unchanged settings and no failed searches:

| Method | nDCG@10 | Recall@10 | Precision@1 |
| --- | ---: | ---: | ---: |
| BM25 | 0.66345 | 78.76% | 53.67% |
| E5-base-v2 | 0.71943 | 84.65% | 58.67% |
| Jev, keep 20/50 clusters | **0.78994** | **88.57%** | **71.67%** |

The paired 95% bootstrap interval for Jev's nDCG@10 gain over E5 is **+0.03243 to +0.10687**; the recall difference's interval includes zero. This supports a ranking-quality gain on this benchmark, not superiority over all retrieval systems. Jev was slower than the warm local baselines: median **9.00 seconds** across all 300 claims, versus **54 ms for E5** and **5 ms for BM25** on the 30-claim timing sample. The full test used **USD 21.44** in known request charges. See [the M7 report](docs/reports/m7-scifact-2026-11-11.md) for protocol, independent continuation results, timing limits, and cost accounting.

## Status, documentation, and contributions

This is a development preview with a shared retrieval core, browser/API, ingestion, and Docker support. Local Linux/arm64 container operation and the browser have been tested. Production capacity, an external host/proxy deployment, and general provider token limits remain open. Bounded retries handle transient transport failures; the observed TLS alert's underlying origin is still unresolved. See [transport diagnostics](docs/reports/transport-diagnostics-2026-11-06.md).

Access uses one shared application credential over the configured corpora. Per-user and tenant isolation are outside the implemented scope.

| Document | Purpose |
| --- | --- |
| [OPERATIONS.md](OPERATIONS.md) | Detailed setup, updates, storage, credentials, Docker, and troubleshooting. |
| [DESIGN.md](DESIGN.md) | Retrieval behavior, API contracts, architecture, and scope. |
| [BACKLOG.md](BACKLOG.md) | Remaining public-preview and research work. |
| [Clean-checkout verification](docs/CLEAN_CHECKOUT.md) | Reproduce installation and acceptance from a fresh checkout. |
| [Manual browser checks](docs/BROWSER_CHECK.md) | Exercise the search page and cancellation. |
| [SciFact demo](docs/SCIFACT.md) | Download and prepare a scientific corpus, use the browser, and run bounded evaluations. |

For contributions, run the offline tests and include reproduction steps for changes. Bug reports should include sanitized request IDs/errors and environment details; omit credentials and private query/corpus text. The public-preview history/security review, offline CI, and fresh-checkout verification are tracked in the backlog.

## License and attribution

Project code, documentation, and synthetic demo fixtures use the [MIT license](LICENSE), copyright 2026 Paul Baclace. The included [paper PDF](2610.35868v1.pdf) is the authors' CC BY 4.0 work, with attribution and sources in [research references](docs/references/README.md).

The `example_jev_usage*.json` files are public MultiDoc2Dial request/score examples; their dataset content retains the [upstream Apache-2.0 terms](docs/references/licenses/multidoc2dial-LICENSE). Use `examples/demo-v1.jsonl` for the quickstart. Dependencies, datasets, and model weights retain their own terms; real credentials, downloaded corpora/models, and private traces are excluded from tracked project artifacts.
