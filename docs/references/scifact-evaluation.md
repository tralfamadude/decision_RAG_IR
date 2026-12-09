# SciFact evaluation references and scope

Updated: 2026-11-13. M7 download/preparation, offline baselines, development comparisons, browser configuration, and all 300 frozen test claims are complete. See [the demo sequence](../SCIFACT.md), [source snapshot](scifact-snapshot.json), and [M7 report](../reports/m7-scifact-2026-11-11.md) for evidence and limits.

## Benchmark and published references

BEIR SciFact contains 5,183 scientific abstracts and 300 test claims. BEIR uses the original SciFact public development claims as its test set; compare against that retrieval protocol rather than the original claim-verification leaderboard. Retrieved evidence can support or contradict a claim. The service retrieves evidence; it does not predict a support/refute verdict. Sources: [BEIR dataset listing](https://github.com/beir-cellar/beir#beers-available-datasets), [BEIR dataset card](https://huggingface.co/datasets/BeIR/scifact), [BEIR paper, Appendix D.9](https://arxiv.org/pdf/2104.08663), and [SciFact data schema](https://github.com/allenai/scifact/blob/master/doc/data.md).

| Published system | SciFact nDCG@10 | Primary source |
| --- | ---: | --- |
| BM25 | 0.665 | [BEIR paper, Table 2](https://arxiv.org/pdf/2104.08663) |
| ColBERT | 0.671 | [BEIR paper, Table 2](https://arxiv.org/pdf/2104.08663) |
| BM25 + cross-encoder | 0.688 | [BEIR paper, Table 2](https://arxiv.org/pdf/2104.08663) |
| E5-base-v2 | 0.71944 | [Author model-card MTEB SciFact results](https://huggingface.co/intfloat/e5-base-v2/blob/main/README.md) |

Higher is better. E5's card reports 71.944 on a 0–100 scale, converted here to 0–1. These are reference points from different evaluations, not current leaderboard maxima. The E5 card leaves its SciFact dataset revision unspecified. The same value appears in the locally pinned model card for revision `f52bf8ec8c7124536f0efb74aca902b2995e5bcd`; the [model snapshot](e5-base-v2-snapshot.json) identifies those assets.

Local full-test BM25/E5 nDCG@10 is 0.66345/0.71943, using matched evidence and query IDs. Our lexical tokenizer differs from the published BEIR implementation. Precision and Recall differ because some claims have multiple relevant abstracts. Existing MultiDoc2Dial scores cannot be compared numerically with SciFact scores to infer an improvement. Compare each Jev population against local baselines on exactly the same IDs.

## What the experiment establishes

SciFact is a flat abstract collection with no supplied topic tree. Its corpus schema contains IDs, titles, and abstracts rather than topic-parent assignments. The cluster → abstract tree is constructed from corpus text alone. It is not inherently deeper than center → page → passage, and increased difficulty requires evidence.

M7 tests scientific vocabulary, corpus-only clustering, extractive descriptions, and irreversible pruning. Training compares cluster budgets 5/10/20; the flat control retains all clusters, preserving ancestry context while scoring every abstract. This isolates pruning more closely than changing both the model and hierarchy. The small control diagnoses work/pruning differences rather than proving a general speedup.

The twenty-cluster policy was selected on ten training claims before any held-out Jev scores were inspected. All 300 frozen claims completed without failed searches: Jev/BM25/E5 nDCG@10 is 0.78994/0.66345/0.71943. The paired 95% interval for Jev minus E5 is +0.03243 to +0.10687; the Recall@10 interval includes zero. The first thirty were inspected before funding the remaining 270, which used identical settings and also show a positive nDCG difference. The report identifies populations, intervals, gold survival, latency, and cost; it establishes a quality/cost tradeoff on this setup rather than a universal advantage or speedup. M7 need not block the first public preview.

## Download, provenance, and terms

`decisionrag scifact download` fetches the [official BEIR ZIP](https://public.ukp.informatik.tu-darmstadt.de/thakur/BEIR/datasets/scifact.zip), verifies SHA-256 `536e14446a0ba56ed1398ab1055f39fe852686ecad24a6306c80c490fa8e0165`, and records adjacent provenance/notices. BEIR's MD5 is `5f7d1de60b170fc8027bb7898e2efca1`; SHA-256 is the implementation's integrity pin. Raw downloads stay in `data/`, prepared corpora in `corpora/`, and benchmark artifacts in `runs/`, all ignored and excluded from image context. No downloaded loader/model code or pickle weights execute.

The ZIP has no license file. The original authors' [license notice](https://github.com/allenai/scifact/blob/master/LICENSE.md), retained [locally](licenses/scifact-LICENSE.md), assigns CC BY 4.0 to claims/evidence annotations and ODC-By 1.0 to S2ORC abstracts. The BEIR card separately declares CC-BY-SA-4.0 in its metadata; retain that record without replacing the original component notices with the implementation's MIT license. Attribution and source URLs accompany the download. Commit code, metadata, notices, and original synthetic fixtures rather than dataset text or model weights.
