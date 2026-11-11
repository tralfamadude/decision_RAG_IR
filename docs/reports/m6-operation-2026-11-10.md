# M6 operation acceptance — 2026-11-10

M6 provides a complete-snapshot ingestion command, MIT source/wheel packaging, and non-root Docker release/test images. The acceptance flow is verified through installed-package commands, real HTTP listeners/processes in Linux, and persistent read-only release-container mounts. Provider calls are mocked; no API credits were consumed and no external host was deployed.

## Implemented contract

`decisionrag ingest --input <normalized.jsonl> --corpus-root <directory> --corpus-id <id>` validates a complete UTF-8 document snapshot and publishes through the existing immutable SQLite store. A JSON receipt reports the active revision and document/node counts. The manifest retains the exact input SHA-256 and normalization version. Stable IDs preserve provenance; omitted documents/passages disappear from the new revision. An empty input intentionally publishes an empty corpus. Exactly one publisher is supported per corpus; old revisions remain on disk.

Input and pre-activation failures leave the active revision usable. SQLite/filesystem errors name the input and corpus path without raw data or exception messages. As documented for the store, a directory-sync failure after replacing `ACTIVE` can leave durability uncertain; inspect activation state before retrying. Provider token fit and arbitrary document parsing remain outside this CLI.

The two synthetic MIT fixtures exercise modified text under the same passage ID, removed passages/documents, and a newly added document. They contain no private dataset or credentials.

## Verification

| Environment | Discovered | Passed | Skipped |
| --- | ---: | ---: | ---: |
| Host, `decision_RAG_IR`, Python 3.12.16 | 139 | 137 | 2 container-only tests |
| Linux/arm64 test image, Python 3.12.16 | 139 | 136 | 3 optional tensor tests |

Host tests ran inside the sandbox. Docker daemon operations used approved escalation. The Linux test image ran as UID/GID `10001:10001` with a read-only root filesystem, writable temporary filesystem, external networking disabled, synthetic credentials, and injected HTTPX MockTransport. The package is installed in the image; service/ingestion children run outside a source checkout. The test harness is present only in the test target.

The real-process acceptance sequence verifies:

- Production service entry-point startup, local readiness/liveness, and unauthenticated request rejection without provider probing.
- Initial ingestion and authenticated source-correct HTTP search.
- A held old search remaining on V1 while a separate operator process activates V2; new searches immediately return V2's changed/new source text and exclude omitted IDs.
- An invalid replacement returning an operator failure while V2 remains searchable.
- Graceful SIGTERM shutdown and process restart reopening the same V2 revision. Uvicorn can re-raise SIGTERM after its shutdown-complete log; the test checks cleanup rather than assuming exit code zero.

Additional ASGI checks verify a simulated activation failure leaves both in-flight and new searches on the prior revision. CLI regressions cover source hashes, invalid/missing input, SQLite errors, empty snapshots, and publication/reopen through a separate process. The initial missing CLI and unhandled SQLite write error were observed red before implementation/correction.

Separate release-container checks verified non-root identity, MIT metadata/license, absence of tests/real `.env`, rejection of writes to the persistent corpus bind mount, and updated V2 evidence when that directory is reopened in a newly created container. The image's installed operator entry point also published the fixture through a separate writable mount using the host operator's UID/GID. Only isolated ignored directories under `runs/m6-operation-2026-11-10/` were modified.

## Build and artifacts

The Python base manifest is `sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df`. Safe Chain 1.5.27's Linux-static binaries are verified against the platform hashes in its pinned checksum-bearing installer, whose downloaded SHA-256 was `600ebddcb3aaf1fd53653a8d7985df44528722c0f5ee7eb9fff86f26a1a4e5a8`. Runtime packages and setuptools are pinned exactly, installs use Safe Chain inside the build stage, and `pip check` passes. The runtime omits the proxy, generated CA keys, build/source tree, test harness, private files, and downloaded corpora/models.

Local finalized images (not pushed):

- Release `decision-rag-ir:m6`: `sha256:24e5cd2f81204afd1897e43e79a024a9ff72b6d0f2b153e847df5bb638d5872c`.
- Test `decision-rag-ir:m6-test`: `sha256:f63dfd817a28dcba255728bb9c31ab6a9545d772657154b988a3c990cd5ddfa8`.

The source archive and wheel were inspected for MIT license/metadata, exact runtime pins, required examples/configuration in the source archive, and exclusion of real environment files, local corpora, run artifacts, and model assets. The wheel contains only project modules and package metadata. This checks built artifact contents; it is not a full secret or Git-history audit.

## Remaining work

[The fresh-checkout test sequence](../CLEAN_CHECKOUT.md) is prepared for the user's restarted session after the intended changes are committed and available to clone. README expansion, automated offline CI, and repository/history/hosted-artifact review remain public-preview tasks. No changes were staged/committed, no branch or visibility changed, and no registry publication occurred during M6.

An external Linux host, amd64 execution, reverse-proxy certificates/configuration, workload capacity, general token limits, and the earlier upstream TLS origin remain unvalidated. The Docker/ASGI acceptance evidence establishes local service behavior under a mock provider, not provider availability. Relevant OWASP concerns are supply-chain failures, broken access control, and disclosure through secrets/build contexts/logs; the controls and residual limits are documented in [operations](../../OPERATIONS.md).
