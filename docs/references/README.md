# Research references

Paper and dataset references reviewed on 2026-11-03; server-design references added on 2026-11-04. This directory contains source links; it does not contain a downloaded paper or dataset.

| Source | Use |
| --- | --- |
| [Retriever-Free Retrieval: Navigating Documents with Decision Models, PDF v1](https://arxiv.org/pdf/2610.35868v1) | Requested paper, by Chao Wan, Paul Jünger, Beixi Du, Bodong Liu, Navaneetha Krishnan, and Kilian Q. Weinberger. |
| [Paper HTML v1](https://arxiv.org/html/2610.35868v1) | Section 3: algorithm; Appendix A: data; B: configurations; C: results; F: timing; G: trained judges. |
| [OpenRouter Decisions API](https://openrouter.ai/docs/api/api-reference/alphadecisions/submit-a-decisions-request) | Authoritative request/response contract for the selected backend. |
| [OpenRouter Jev tutorial](https://openrouter.ai/blog/tutorials/how-to-use-jev/) | OpenRouter authentication, typed questions, model identifier, and usage example. |
| [TypeSafe question semantics](https://docs.typesafe.ai/primitives) | Shared state, independent questions, visible instructions, and answer types. |
| [TypeSafe model limits](https://docs.typesafe.ai/models) | Upstream context limits and version identifiers; gateway behavior still needs live verification. |
| [OpenRouter Jev guide](https://openrouter.ai/docs/guides/community/jev) | Gateway context documentation; the M4 training check separately established acceptance of one 25,765-input-token choice request. |
| [NIST trec_eval v10.0](https://github.com/usnistgov/trec_eval/releases/tag/v10.0) | Independent Recall and linear-gain nDCG checks, including complete-qrel denominators for failed retrievals. |
| [TypeSafe choice](https://docs.typesafe.ai/primitives/choice) | Option distributions and option limit. |
| [IBM MultiDoc2Dial](https://github.com/IBM/multidoc2dial) | Original data/code and preprocessing entry points. |
| [BEIR SciFact](https://huggingface.co/datasets/BeIR/scifact) | Corpus size, formats, retrieval splits, and download links. |
| [SciFact evaluation notes](scifact-evaluation.md) | Published baseline scores, constructed-hierarchy limitations, and the planned M7 download/demo workflow. |
| [SciFact schema](https://github.com/allenai/scifact/blob/master/doc/data.md) | Abstracts, claims, and evidence annotations. |
| [BEIR](https://github.com/beir-cellar/beir) | Dataset archives and standard retrieval evaluation. |
| [DAPR](https://huggingface.co/datasets/UKPLab/dapr) | Natural Questions edition, document membership, corpus sizes, and splits. |
| [E5-base-v2](https://huggingface.co/intfloat/e5-base-v2) | Proposed offline features and compact dense baseline; prefixes and input limit. |
| [OWASP Top 10:2025](https://top10.owasp.org/2025/) | Security risk categories relevant to data ingestion and API use. |
| [FastAPI lifespan](https://fastapi.tiangolo.com/advanced/events/) | Ownership of shared clients and application startup/shutdown. |
| [FastAPI workers](https://fastapi.tiangolo.com/deployment/server-workers/) | Process model; quota coordination is required before adding processes. |
| [SQLite URI options](https://www.sqlite.org/uri.html) | Read-only opening of published corpus revisions. |
| [SQLite file lifecycle](https://www.sqlite.org/howtocorrupt.html) | Avoid modifying or renaming live database files during publication. |

The design distinguishes published facts, provider documentation, project choices, and facts still requiring live verification. M2 verified model access with a synthetic check. M4 preparation and BM25 evaluation now use the pinned [MultiDoc2Dial snapshot](multidoc2dial-snapshot.json), upstream preprocessing commit, and official loader revision recorded there. The source audit matches corpus/query counts, while stored passage text deliberately preserves raw slices rather than upstream rendered strings. No paper-score reproduction is claimed.

MultiDoc2Dial attribution: Song Feng, Siva Sankalp Patel, Hui Wan, and Sachindra Joshi, “MultiDoc2Dial: Modeling Dialogues Grounded in Multiple Documents,” EMNLP 2021. The IBM dataset card and source repository identify Apache-2.0 terms; retain the [upstream license](licenses/multidoc2dial-LICENSE). The dataset is downloaded separately and is not relicensed under this project's MIT license. The adjacent-span grouping and eligibility rules were implemented from the pinned sources without executing their loader/training environment.

The lexical baseline uses positive RSJ IDF and the standard `k1=1.2`, `b=0.75` parameters described in the [Apache Lucene BM25 implementation](https://github.com/apache/lucene/blob/main/lucene/core/src/java/org/apache/lucene/search/similarities/BM25Similarity.java). It is an independent full-precision implementation with its own declared tokenizer; it is not claimed to be bit-identical to Lucene or the paper's baseline.

The external evaluator check uses NIST's v10.0 source archive, SHA-256 `7f5a1b81f1c79bbd0bd7431a8793eb29db7517a23e71e0411055f27143d2b6ce`, compiled locally with Clang inside the sandbox without installing a package. That release reports `trec_eval version 10.0-rc3`. The command uses `-q -c -m recall.1,5,10 -m ndcg_cut.1,5,10`. Run-file scores decrease strictly with the saved explicit rank because `trec_eval` ignores the rank column. The `-c` flag retains judged queries with no retrieved results as zero in aggregate scores. Numerical comparisons allow 0.00005001 for its four-decimal output; this is a precision tolerance, not a difference in gain convention.

The recovery/baseline audit additionally verifies `P.1,5,10`, `recip_rank`, and `map` against that same evaluator on original/recovered rankings and a graded fixture. With one positive qrel per selected query, Precision@1 equals Recall@1 and MAP equals MRR over the supplied rankings. These identities do not hold generally for multiple relevant passages.

The matched E5 comparison uses [intfloat/e5-base-v2](https://huggingface.co/intfloat/e5-base-v2), revision `f52bf8ec8c7124536f0efb74aca902b2995e5bcd`, with the source card's prefixes, masked mean pooling, unit normalization, and 512-token limit. [The pinned snapshot](e5-base-v2-snapshot.json) records verified safetensors/tokenizer hashes and canonical sources. The model card identifies MIT terms. See [the recovery and baseline report](../reports/m4-recovery-and-baselines-2026-11-08.md) for query-format, truncation, training/evaluation, and timing limits; this is one untuned dense baseline, not a reproduction of the paper's 8B embedding-plus-reranker pipeline.

M5's HTTP service uses the documented [FastAPI lifespan](https://fastapi.tiangolo.com/advanced/events/), [Pydantic strict validation](https://docs.pydantic.dev/latest/concepts/strict_mode/), [Starlette request/disconnect semantics](https://github.com/Kludex/starlette/blob/master/starlette/requests.py), and [Uvicorn shutdown/logging settings](https://uvicorn.dev/settings/). Startup and health check only local state; actual upstream attempts share the existing HTTPX client/adapter contract. The implementation and tests pin the installed framework versions in `requirements.txt` rather than relying on unversioned documentation as runtime guarantees.

## M6 packaging and operation references

- [Safe Chain 1.5.27 release](https://github.com/AikidoSec/safe-chain/releases/tag/1.5.27): downloaded and inspected its checksum-bearing installer (SHA-256 `600ebddcb3aaf1fd53653a8d7985df44528722c0f5ee7eb9fff86f26a1a4e5a8`). Docker verifies the corresponding Linux-static amd64/arm64 binary hashes before executing it; its CI shims protect Python dependency installs in the build stage.
- [Docker build context](https://docs.docker.com/build/concepts/context/), [build-secret guidance](https://docs.docker.com/build/building/secrets/), and [bind mounts](https://docs.docker.com/engine/storage/bind-mounts/): context exclusions, keeping credentials out of builds, and read-only service mounts with a separate operator publisher.
- [Nginx proxy module](https://nginx.org/en/docs/http/ngx_http_proxy_module.html) and [TLS module](https://nginx.org/en/docs/http/ngx_http_ssl_module.html): single-host HTTPS integration guidance. No real host/proxy configuration has been deployed or validated.
