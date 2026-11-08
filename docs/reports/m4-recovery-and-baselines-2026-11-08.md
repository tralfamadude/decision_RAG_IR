# M4 failure recovery and matched baselines — 2026-11-08

All 38 originally transport-failed query entries were recovered. On the 255 frozen validation queries, choice Recall@1 rose from **49.41% to 54.51%**, and binary Recall@1 from **44.71% to 48.24%**. An additional exact full-corpus E5-base-v2 run provides a matched dense baseline, alongside BM25. The recovered configurations outperform both tested baselines on Recall@1/5/10, MRR@20, and nDCG@10 for this pilot. These are sample-specific results, not a published-system leaderboard claim.

## Recovery protocol and audit

Targets were exactly the 38 failed original entries: 3 training binary, 5 training choice, 12 validation binary, and 18 validation choice. No successful original query was replayed or selected according to its relevance score.

Recovery reused completed judgments only when the full serialized request SHA-256 matched. All 151 original successful partial-batch judgments retain their request IDs, probabilities, usage, model identity, and provenance. Missing/cancelled work was submitted to the same pinned `typesafe/jev-1.13-20260917` model with unchanged prompts, evidence, routing budgets, binary/choice byte ceilings, and query history. Each recovery attempt used a fresh HTTP client with the original within-query pooling/concurrency policy. Recovery allowed up to three attempts per failed query; the first complete result was used, without choosing the best score.

There were 39 recovery attempts, including one additional transport failure, and 281 new call records. Cached returns totaled 155: the 151 distinct original judgments plus four returns from partial recovery work. All 38 targets ultimately completed. The original JSONL file hash and all 612 originally successful rankings remain unchanged. Independent reconstruction verified all 436 recovery-attempt request envelopes, including 5,553 intact leaf-text instances.

Each recovered query uses its **original pre-query page memory**. Recovered winners are not inserted into later queries' original contexts. This isolates filling the original missing entries. The combined recovery report is a diagnostic with recovered entries; it is not an uninterrupted rerun of all dialogues with propagated failure-free memory. Original results and failures remain available in the [M4 pilot report](m4-pilot-2026-11-06.md).

## Validation comparison

All rows search the full 4,110-passage corpus and use the same 255 query IDs, exact passage-ID qrels, and observed five preceding utterances plus the current query. Each query has one positive labeled passage. Percentages below refer to recall; MRR and nDCG are on a 0–1 scale. All stored rankings contain up to twenty results.

| Method | Recall@1 / Precision@1 | Recall@5 | Recall@10 | MRR@20 | nDCG@10 |
| --- | ---: | ---: | ---: | ---: | ---: |
| BM25 | 22.75% | 44.71% | 58.43% | 0.3339 | 0.3869 |
| E5-base-v2 | 25.49% | 58.82% | 70.59% | 0.3880 | 0.4611 |
| Binary, original failures counted as zero | 44.71% | 73.73% | 80.78% | 0.5752 | 0.6299 |
| Binary, recovered entries | 48.24% | 78.04% | 85.10% | 0.6137 | 0.6696 |
| Choice, original failures counted as zero | 49.41% | 74.51% | 78.04% | 0.6054 | 0.6467 |
| Choice, recovered entries | **54.51%** | **81.18%** | 84.71% | **0.6631** | **0.7065** |

Recovery gained nine additional rank-one gold hits for validation binary and thirteen for validation choice. Recovery does not imply that every completed query retrieves the gold passage. Ranking errors remain after transport recovery.

Training Recall@1/5/10 was 25.71/54.29/65.71% for E5, 47.14/74.29/82.86% for recovered binary, and 40.00/74.29/85.71% for recovered choice. Training still favors binary at rank one; no additional prompt, navigation, or model tuning followed these results.

## Precision and the evaluator

`trec_eval` supports Precision@k (`-m P.1,5,10`), mean reciprocal rank (`-m recip_rank`), average precision (`-m map`), and nDCG (`-m ndcg_cut.1,5,10`). It is an evaluator, not a fixed benchmark or leaderboard. [NIST precision implementation](https://github.com/usnistgov/trec_eval/blob/main/m_P.c), [reciprocal rank implementation](https://github.com/usnistgov/trec_eval/blob/main/m_recip_rank.c).

| Method | Precision@1 | Precision@5 | Precision@10 |
| --- | ---: | ---: | ---: |
| BM25 | 22.75% | 8.94% | 5.84% |
| E5-base-v2 | 25.49% | 11.76% | 7.06% |
| Binary, recovered entries | 48.24% | 15.61% | 8.51% |
| Choice, recovered entries | 54.51% | 16.24% | 8.47% |

With exactly one positive qrel per query, `Precision@1 = Recall@1` and `Precision@k = Recall@k / k`. Thus Precision@5 cannot exceed 20%, and Precision@10 cannot exceed 10% on this setup. A low-looking Precision@10 does not mean the other passages were manually judged useless: this dataset supplies one gold grounding passage, and other IDs can contain relevant or duplicate evidence. MRR@20 measures how early that labeled passage appears; MAP on the supplied top-twenty rankings is numerically identical here because there is one positive qrel. nDCG@10 discounts a correct passage appearing lower in the top ten.

All Recall, Precision, reciprocal-rank/MAP, and linear-gain nDCG values were cross-checked against the previously checksum-pinned NIST `trec_eval` v10.0. Thirteen evaluator runs cover BM25, E5, original/recovered binary and choice on both splits, plus a graded/failed-query fixture. Per-query and aggregate values match within four-decimal output rounding. The `-c` option keeps missing/failed rankings in the full judged-query denominator. Strictly descending synthetic scores preserve explicit saved ranks. New metric fixtures passed red/green tests before the comparison was calculated.

## Paired validation evidence against E5

Recall differences in percentage points, with 95% percentile intervals from 2,000 paired bootstrap draws resampling all forty dialogues (seed `20261103`):

| Comparison | Recall@1 difference [95% interval] | Recall@5 | Recall@10 |
| --- | ---: | ---: | ---: |
| Original binary − E5 | +19.22 [+11.20, +27.56] | +14.90 [+6.54, +23.19] | +10.20 [+2.05, +18.11] |
| Original choice − E5 | +23.92 [+16.22, +31.85] | +15.69 [+7.72, +23.83] | +7.45 [−0.41, +15.23] |
| Recovered binary − E5 | +22.75 [+14.18, +31.40] | +19.22 [+11.60, +26.77] | +14.51 [+7.22, +21.67] |
| Recovered choice − E5 | +29.02 [+21.14, +37.10] | +22.35 [+15.00, +29.60] | +14.12 [+7.60, +20.62] |

The original results already show a substantial rank-one advantage against this E5 configuration, including transport failures. Recovery additionally clarifies retrieval quality when missing judgments become available. The recovered configurations' recall intervals exclude zero against E5 at all three cutoffs. These unadjusted intervals describe this sampled comparison, not universal superiority over dense retrieval or proof that hierarchy alone caused the advantage.

## E5 configuration and limits

The comparison uses the public [intfloat/e5-base-v2](https://huggingface.co/intfloat/e5-base-v2) model at revision `f52bf8ec8c7124536f0efb74aca902b2995e5bcd`. Its 437,955,512-byte safetensors file matches the upstream SHA-256 `d0d559c47d5f71b1d280b13b62a2657f3e3bc70c0786f9ab91a36545e6a8f693`. All model/tokenizer file hashes and canonical sources are retained in the [snapshot record](../references/e5-base-v2-snapshot.json). Model terms are MIT per the source model card; no weights are committed or relicensed.

E5 uses its documented `query: ` / `passage: ` prefixes, masked mean pooling, L2 normalization, and exact full-corpus cosine ranking. Passage inputs use the same original title, heading path, and full source text as BM25 before E5's model-limit truncation. Query text puts the current query first and the five preceding utterances newest to oldest, retaining the same permitted utterances; BM25 uses their chronological concatenation. DecisionRAG additionally uses its declared hierarchy and retrieval-derived page memory. This is a practical method comparison, not an isolated ablation of memory or hierarchy.

The 512-token E5 limit truncated **102/4,110 passages (2.48%)**. No selected query was truncated; the longest query was 223 tokens. The longest complete passage input was 3,620 tokens. Text in the source corpus remains unchanged. There was no model fine-tuning, query rewriting, candidate injection, reranker, or validation-driven configuration selection. This is one untuned dense configuration; stronger fine-tuned retrievers and dense-plus-reranker systems remain untested locally.

The entire E5 run used local CPU inference inside the sandbox with Python 3.12.16, PyTorch 2.15.0, Transformers 5.22.1, NumPy 2.5.4, float32, eight CPU threads, batch size sixteen, and length-grouped padding. Corpus encoding took 99.80 seconds; validation query-batch encoding took 4.43 seconds and exact ranking 0.33 seconds. These batched timings are not per-request service latency or a fair end-to-end latency comparison with live Jev calls. Inference was offline, read only pinned local safetensors, and disabled remote model code. Optional packages were installed through Safe Chain outside the sandbox in the project conda environment, with existing runtime pins constrained. All 102 project tests and five one-shot recovery/metric tests pass.

## Interpretation against published systems

This strengthens the pilot evidence: DecisionRAG outperforms two baselines evaluated on the exact same query IDs and corpus. It does not establish state-of-the-art performance. Published [DecisionRAG Table 10](https://arxiv.org/html/2610.35868v1) reports Jev at 47.4/76.2/83.6% on all 4,201 validation turns; the [UGent-T2K passage retriever](https://aclanthology.org/2022.dialdoc-1.12.pdf) reports 57.0/82.1/88.3%. Their larger evaluation sets, representations, training, and failure handling differ. Recovered pilot scores cannot be ranked directly against those published numbers. A stronger next comparison would run fine-tuned DPR or a dense-plus-reranker baseline on the same frozen sample, or reproduce the full validation protocol with a separately approved inference budget.

## Cost, artifacts, and security

New recovery cost was **USD 0.151208736**. Conservative total accounted spend, including original M4 development, the transport probe, and recovery, is **USD 3.803452716 of USD 4**. A fresh read-only key-usage check at **2026-11-08T23:37:12.415723+00:00** confirmed the total within the allowance. Conservative accounting includes known request charges awaiting cumulative-counter updates; failed/cancelled per-call billing is not assumed free. E5 inference made no paid API calls.

Local ignored artifacts:

- `runs/m4-recovery-2026-11-07/`: frozen target/code manifest, recovery attempts, newly billed call records, cumulative billing snapshots, final cost confirmation, immutable-original/cache/context audit, recovered rankings/paired statistics, evaluator inputs/outputs, comparison statistics, and the one-shot recovery/scoring tests and scripts.
- `runs/m4-e5-2026-11-08/`: pinned model/source/code/environment manifest, original evidence-ID rankings and cosine scores, truncation counts, timings, and BM25 paired intervals.
- `data/models/e5-base-v2/`: local pinned safetensors/tokenizer files and their source/hash manifest.

Relevant OWASP risks are diagnostic information disclosure and model supply-chain execution. Detailed traces stay in operator-controlled ignored artifacts; no credentials, raw exception messages, or query/evidence payload dumps are added to logs. Model loading uses verified safetensors and `trust_remote_code=False`; core service dependencies remain separate from the optional benchmark lock. The underlying TLS defect remains unresolved, and recovery does not establish production availability.
