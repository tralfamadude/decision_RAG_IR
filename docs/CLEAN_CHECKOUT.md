# Clean-checkout verification

Use this sequence in the fresh session after the changes being reviewed are committed and available from the repository. Record the tested commit. The repository can remain private throughout this check. These commands assume a local Docker daemon, Safe Chain, Conda, Git, and a shell initialized for Conda. Run from a new checkout; do not copy the old `.env`, corpus, downloaded model, or `runs/` directory into it.

## 1. Clone and restart the session

From a parent directory where `decision_RAG_IR-clean` does not already exist:

```bash
git clone git@github.com:tralfamadude/decision_RAG_IR.git decision_RAG_IR-clean
cd decision_RAG_IR-clean
git rev-parse HEAD
git status --short
```

Expect a clean working tree and the intended commit. Reopen the session with this checkout as the workspace before proceeding. Do not switch branches or delete an existing checkout to run this sequence.

## 2. Verify host installation and offline tests

Use the project environment `decision_RAG_IR`. If it is absent, create it with `conda create -n decision_RAG_IR python=3.12.16 -y`; otherwise activate the existing environment. Do not install into base. The Docker step below provides a separate dependency environment even when this host environment already exists.

```bash
conda activate decision_RAG_IR
python --version
aikido-python -m pip install -r requirements.txt setuptools==84.2.1
aikido-python -m pip install --no-build-isolation --no-deps .
python -m pip check
python -m unittest discover -s tests -v
decisionrag --help
decisionrag-serve --help
```

The current suite discovers 167 tests. The two real-socket/container tests skip on the host. Five additional tensor/clustering tests skip when their optional dependencies are absent. Every other test must pass. No test needs a real API key, `.env`, downloaded corpus, or E5 model. Host tests run inside the normal sandbox; Safe Chain installs may require escalation for its local proxy.

## 3. Run the isolated Linux acceptance sequence

The build downloads the pinned base image, verified Safe Chain binary, and pinned Python packages. The test run itself has no external networking and uses fake credentials and a mock provider.

```bash
docker info --format '{{.OSType}} {{.Architecture}} {{.ServerVersion}}'
docker build --target test -t decision-rag-ir:checkout-test .
docker run --rm --network none --read-only \
  --tmpfs /tmp:rw,noexec,nosuid,size=128m \
  decision-rag-ir:checkout-test
docker build -t decision-rag-ir:local .
docker run --rm --network none --entrypoint python decision-rag-ir:local --version
docker run --rm --network none --entrypoint decisionrag decision-rag-ir:local --help
```

Expect 167 discovered tests, with only the five optional tensor/clustering tests skipped. In particular, both `ContainerAcceptanceTests` must execute and pass. They use the installed package outside its source checkout, launch real Uvicorn processes, authenticate real HTTP requests, hold an old search across publication, verify exact updated source text/deletions, reject an invalid replacement without damaging the active revision, and restart the server against the same persisted corpus. They also check the production service entry point starts and answers local health/unauthorized requests without a paid provider probe. The release image excludes the test helper.

## 4. Try the operator commands without inference

The following creates an ignored local demonstration corpus. These are complete replacements, so use only the `demo` corpus created by this sequence.

```bash
python -m decisionrag.cli ingest --input examples/demo-v1.jsonl --corpus-root corpora --corpus-id demo
python -m decisionrag.cli ingest --input examples/demo-v2.jsonl --corpus-root corpora --corpus-id demo
git status --short
```

Each command must return a JSON receipt with a different `revision_id`, two documents, and respectively five/four nodes. V2 removes the parking document and hours passage, changes the replacement instructions, and adds appointment booking. These are synthetic MIT-licensed fixtures; `example_jev_usage*.json` are unrelated research examples. Corpus files and build artifacts must stay ignored; the Git working tree should remain clean.

## 5. Optional paid service smoke

This phase contacts OpenRouter and consumes the operator's credits. First reconcile the current usage and remaining approved allowance as described in `OPERATIONS.md`. Offline acceptance does not establish current upstream availability.

Copy `.env.example` to `.env` and `service-config.example.json` to `service-config.json` only when those local files do not already exist. Set a valid private `OPENROUTER_API_KEY` and a separate random `APP_API_KEY` of at least 32 characters; restrict `.env` to mode 600. Both local files are ignored. Start with the published `demo` fixture and follow [the service instructions](../OPERATIONS.md#running-the-m5-search-service), or [the Docker instructions](../OPERATIONS.md#running-the-m6-container).

From a second terminal, confirm `/health/live` and `/health/ready` return 200 and an unauthenticated search returns 401. Then use the authenticated Python client example in operations with `top_k=20` and a membership-card query. Capture its `corpus_revision` and source IDs. Publish V1, search, publish V2, search, stop/restart the service with the same corpus directory, and search again. Expect V1's IDs `{replacement, hours, parking-lot}`, then V2's `{replacement, booking}`; the V2 revision/text must persist after restart. The fixture's policy retains all two documents and their passages, so this check verifies source/update behavior rather than model relevance quality. Keep each search within configured deadlines/retry limits; retain sanitized diagnostics if the provider fails.

The browser alternative is the root service URL. Enter the separate `APP_API_KEY`, click **Load corpora**, choose `demo`, and search with a maximum of 20 passages. Verify the same source IDs/revision before and after publication/restart. Follow [the manual browser checks](BROWSER_CHECK.md); `hold` is a synchronization query only on the disposable mock-provider server, not on a real service. Do not launch/control Chrome automatically during this session.

The default host/container listener is port 9000. If this session's disposable mock demo still occupies it, stop only `decisionrag-browser-check-9000` before starting the real service. This does not require changing your browser tabs or profile.

## 6. Record the result

Record the commit, host/container Python versions, image ID/architecture, test totals/skips, installation/entry-point results, and any paid usage separately. Report any deviation before marking the clean-checkout item complete. A full history/hosted-artifact security review, README review, and production capacity/TLS investigation remain separate backlog work. Do not change repository visibility as part of this sequence.
