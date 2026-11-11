# decision_RAG_IR

An implementation of [https://arxiv.org/abs/2610.35868v1] 

The shared retrieval core, benchmark tooling, authenticated HTTP service, operator ingestion CLI, and Docker packaging are implemented. See [operations](OPERATIONS.md) for setup, the [clean-checkout test sequence](docs/CLEAN_CHECKOUT.md), and [the backlog](BACKLOG.md) for public-preview work. Start the configured service with `python -m decisionrag.service --config service-config.json`; `.env.example` and `service-config.example.json` contain credential-free templates.

To try searches in a browser, open `http://127.0.0.1:8000/` after starting the service. Enter your separate `APP_API_KEY`, load the configured corpora, and search. The [browser page](OPERATIONS.md#browser-search-page) shows original passages and source details; real searches use your OpenRouter credits.

The included `2610.35868v1.pdf` is the authors' CC BY 4.0 research paper; see [research references](docs/references/README.md) for attribution. The `example_jev_usage*.json` files are supplied MultiDoc2Dial request/score examples, not configuration files. Their dataset content retains the [upstream Apache-2.0 terms](docs/references/licenses/multidoc2dial-LICENSE).
