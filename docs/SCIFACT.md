# Try the SciFact scientific-search demo

SciFact supplies 5,183 scientific abstracts. The application constructs 50 topic clusters offline, then uses Jev to select clusters and rank whole abstracts. It retrieves evidence relevant to a claim, whether supporting or contradicting it; it does not generate a verdict or answer. Dataset files, model weights, published corpora, and private evaluation traces are downloaded/generated separately and ignored by Git.

## Download and prepare

First complete the [README environment and credential setup](../README.md#quickstart). Use the project conda environment. Install the optional local preparation packages through Safe Chain:

```bash
conda activate decision_RAG_IR
aikido-python -m pip install -r requirements-benchmark.txt
decisionrag scifact download
```

The download command verifies the pinned official BEIR ZIP before writing it to `data/raw/scifact/scifact.zip`. A matching existing archive is reused; a damaged archive is rejected without replacement. Adjacent `.source.json` and `.NOTICE.md` files retain provenance and attribution. `python -m decisionrag.cli scifact` is the equivalent source-checkout entry point.

Download the checksum-pinned E5 model once, using only the listed public safetensors/tokenizer files:

```bash
python - <<'PY'
import json
from datetime import datetime, timezone
from pathlib import Path
from huggingface_hub import snapshot_download

source = json.loads(Path('docs/references/e5-base-v2-snapshot.json').read_text())
destination = Path('data/models/e5-base-v2')
snapshot_download(repo_id=source['model'], revision=source['revision'],
                  allow_patterns=list(source['files']), local_dir=destination)
source['downloaded_at_utc'] = datetime.now(timezone.utc).isoformat()
(destination / 'source-manifest.json').write_text(json.dumps(source, indent=2) + '\n')
PY
```

Then prepare offline, using a new output directory:

```bash
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 LOKY_MAX_CPU_COUNT=4 \
  decisionrag scifact prepare \
  --archive data/raw/scifact/scifact.zip \
  --model-path data/models/e5-base-v2 \
  --output runs/scifact-preparation --corpus-root corpora
```

Preparation verifies model hashes before loading local safetensors; it executes no downloaded model/dataset code. It validates all source IDs and 919 training/339 test relevance labels, builds clusters from corpus text alone, and publishes `scifact` plus an audit-only `scifact-flat` snapshot. The tree contains 50 topics and 5,183 abstract nodes, with one parent per abstract. Abstract text and benchmark IDs are preserved exactly. E5's 512-token truncation affects only offline embeddings, never the stored text or Jev evidence.

The preparation directory contains frozen training/test IDs, separate qrels, cluster assignments/descriptions, safe NumPy vectors, immutable source/build manifests, and BM25/E5 baseline reports. Both baselines search the full corpus; no baseline candidates are supplied to Jev. Preparation uses local CPU and storage and costs **$0 in model API fees**. The optional model download is about 438 MB for weights. Exact CPU time depends on the machine; the original run's timing/truncation counts are recorded in its manifest.

## Use the browser

Start the ordinary service with the separate scientific-corpus configuration:

```bash
decisionrag-serve --config service-config.scifact.example.json --env-file .env
```

If another demo already owns port 9000, stop that process first. In this workspace, the earlier mock browser container can be stopped with `docker stop --timeout 15 decisionrag-browser-check-9000` when you are ready to replace it. No browser needs to be launched or controlled by a test runner.

1. Open **http://127.0.0.1:9000/** yourself, enter the private `APP_API_KEY`, and click **Load corpora**.
2. Select **scifact** and request three results. To try a downloaded training example with exactly the benchmark's query instructions, print one locally and paste it into the query field:

   ```bash
   python - <<'PY'
   import json
   from pathlib import Path
   from decisionrag.scifact_eval import CLAIM_PREFIX
   rows = json.loads(Path('runs/scifact-preparation/train-queries.json').read_text())
   print(CLAIM_PREFIX + rows[0]['text'])
   PY
   ```

3. Click **Search**. Inspect paper titles, full abstract text, source IDs, `scifact:abstract:<ID>` locators, and the corpus revision. The corresponding training qrels are available locally for checking relevance; they never enter search requests.

The example keeps 20 of 50 clusters, scores their abstracts, and applies a single choice rerank to the best 20 before returning the requested result count. Returning three instead of twenty does not reduce this internal shortlist. The benchmark adds explicit support-or-contradiction instructions to claim text; ordinary browser/API inputs are used as entered.

Searches are billed to your OpenRouter account. The ten-claim development sample averaged about **$0.071 per query** at 20 clusters; this is historical measured usage, not a fixed price or production quota. The browser service uses bounded retries but does not inherit the benchmark controller's spending cap. Use an OpenRouter key limit for an ongoing demo. Model weights and optional preparation packages are unnecessary in the serving container once the corpus is prepared.

## Reproduce a bounded experiment

The scientific evaluation uses the same search implementation as the service, without dialogue memory. Its default invocation does not read credentials or run inference:

```bash
python -m decisionrag.scifact_eval
```

An explicitly enabled run needs a new output directory and a shared budget directory. For example, this performs **one billed training query** with a USD 1 study cap:

```bash
python -m decisionrag.scifact_eval --live \
  --artifacts runs/scifact-preparation --output runs/scifact-training-check \
  --budget-root runs/scifact-study-budget --max-cost-usd 1 \
  --split train --variant tree --cluster-budget 20 --max-queries 1
```

The budget directory fixes the lifetime key-usage baseline and allowance across subsequent runs. An explicitly approved additional allowance can use a separately recorded phase budget while retaining the original baseline, ledger, and results; aggregate all phases when reporting total study spend. Keep one benchmark process active at a time. Every batch reserves a conservative three-attempt cost using current model-endpoint pricing, includes in-flight reservations, and retains a USD 0.25 operating reserve. Unknown failed-attempt charges remain explicit and conservatively reserved; they are not treated as free. Account usage is checked before and after each run. An estimate is not a provider-enforced billing guarantee; the key's own limit remains the backstop.

Training supports cluster budgets 5/10/20. `--variant flat` keeps every cluster and scores all 5,183 abstracts with the same ancestry and scoring conventions, isolating pruning without changing evidence inputs. The separate `scifact-flat` snapshot is an ingestion audit artifact, not that experimental control. Controls should remain small because they are expensive.

Freeze prompts, hierarchy, budgets, and code before `--split test`. Test claims use a fixed seeded shuffle; `--max-queries 30` chooses its first 30, while zero selects all 300. `--query-offset` continues the frozen independent-claim order without repeating earlier IDs. Reports distinguish attempted, failed, and unattempted claims, retain complete attempt/pruning traces, and compare the exact same query IDs against both saved baselines. Never interpret a partial run as the full benchmark or tune settings using its test results.

The completed full-300 run reached nDCG@10 of 0.78994, versus 0.71943 for E5 and 0.66345 for BM25, with no failed searches. Its median Jev latency was about nine seconds and known test-request charges totaled USD 21.44. See [the M7 report](reports/m7-scifact-2026-11-11.md) for paired intervals, timing/cost tradeoffs, and remaining public-preview work, and [the source snapshot](references/scifact-snapshot.json) and [original upstream terms](references/licenses/scifact-LICENSE.md) for provenance. The BEIR card's license metadata differs from the original authors' component notices; both are retained, separately from this implementation's MIT license.
