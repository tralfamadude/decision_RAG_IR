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
| [TypeSafe choice](https://docs.typesafe.ai/primitives/choice) | Option distributions and option limit. |
| [IBM MultiDoc2Dial](https://github.com/IBM/multidoc2dial) | Original data/code and preprocessing entry points. |
| [BEIR SciFact](https://huggingface.co/datasets/BeIR/scifact) | Corpus size, formats, retrieval splits, and download links. |
| [SciFact schema](https://github.com/allenai/scifact/blob/master/doc/data.md) | Abstracts, claims, and evidence annotations. |
| [BEIR](https://github.com/beir-cellar/beir) | Dataset archives and standard retrieval evaluation. |
| [DAPR](https://huggingface.co/datasets/UKPLab/dapr) | Natural Questions edition, document membership, corpus sizes, and splits. |
| [E5-base-v2](https://huggingface.co/intfloat/e5-base-v2) | Proposed offline features and compact dense baseline; prefixes and input limit. |
| [OWASP Top 10:2025](https://top10.owasp.org/2025/) | Security risk categories relevant to data ingestion and API use. |
| [FastAPI lifespan](https://fastapi.tiangolo.com/advanced/events/) | Ownership of shared clients and application startup/shutdown. |
| [FastAPI workers](https://fastapi.tiangolo.com/deployment/server-workers/) | Process model; quota coordination is required before adding processes. |
| [SQLite URI options](https://www.sqlite.org/uri.html) | Read-only opening of published corpus revisions. |
| [SQLite file lifecycle](https://www.sqlite.org/howtocorrupt.html) | Avoid modifying or renaming live database files during publication. |

The design distinguishes published facts, provider documentation, proposed implementation choices, and facts that still require live verification. Data downloads, model access, and paper score reproduction have not been tested.
