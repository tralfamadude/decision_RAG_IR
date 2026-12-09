# Transport diagnostics — 2026-11-06

Status as of 2026-11-11: further investigation and live transport probes are deferred at the user's request. Connection reuse and existing bounded retries remain enabled. Follow-up experiments below are proposals for when this work is resumed.

The new instrumentation reproduced a specific TLS failure on the client → OpenRouter connection: `ssl.SSLError`, errno `1`, library `SSL`, reason `SSLV3_ALERT_BAD_RECORD_MAC`. It occurred on a reused HTTP/1.1 connection while waiting for response headers, after the client completed writing the request. This identifies the failure mechanism for this new event; the earlier 38 M4 errors lack enough detail to assign them the same cause.

## Instrumentation

Every real adapter attempt now records UTC start time, monotonic elapsed seconds, exact request byte count, HTTPcore transport event names, and the exception cause chain. Exception details contain class names, integer errno, and restricted SSL library/reason tokens. Free-form exception messages, URLs, headers, trace-event info dictionaries, credentials, and query/corpus text are excluded.

The trace distinguishes TCP connection establishment, TLS negotiation, request header/body writes, response header/body reads, and connection cleanup. Retry attempts retain separate diagnostics. Cancellation preserves completed attempts during retry waits and the current attempt during a request; the navigator retains cancelled sibling attempts separately from the initiating transport failure. Cancelled requests remain billing-unknown.

Red/green tests cover nested SSL causes, read/pool timeouts, protocol errors, socket reset causes, byte counts, UTC timestamps, secret exclusion, retry isolation, caller cancellation, retry-wait cancellation, and cancelled sibling traces. All **98 tests pass** inside the sandbox. No new dependencies were installed. Inference payload serialization, scoring, model selection, TLS verification, retry settings, and connection-pool defaults are unchanged.

The implementation uses the documented asynchronous [HTTPX trace extension](https://www.python-httpx.org/advanced/extensions/), recording event names rather than their potentially sensitive info dictionaries.

## Controlled live probe

Reconstructed 100 complete request envelopes from successful saved **training** traces: ninety binary and ten choice requests, selected with seed `20261106`. Each reconstructed envelope matched its original SHA-256 hash. All three profiles used the same ordered payloads and pinned `typesafe/jev-1.13-20260917`, with one attempt per call. These are transport probes, separate from benchmark scoring. Validation queries and original M4 results were not modified.

| Profile | Requests | Successful | Transport failures |
| --- | ---: | ---: | ---: |
| Pooled connections, sequential | 100 | 100 | 0 |
| Pooled connections, concurrency four | 100 | 99 | 1 |
| Fresh connections, concurrency four | 100 | 100 | 0 |

Each group completed independently; a failed request did not cancel the other diagnostic requests. The three profiles ran consecutively, so time and order can confound comparisons. One error does not establish a statistically reliable difference between these connection policies or justify disabling pooling in production.

The failed request began at **2026-11-06T21:36:40.748430+00:00**, took **0.030722 seconds**, and contained **37,076 bytes**. Its transport sequence was:

```text
http11.send_request_headers.started
http11.send_request_headers.complete
http11.send_request_body.started
http11.send_request_body.complete
http11.receive_response_headers.started
http11.receive_response_headers.failed
http11.response_closed.started
http11.response_closed.complete
```

There was no TCP/TLS establishment event for this request, consistent with reuse of an established connection. It produced no complete HTTP response, status, provider request ID, or usage record. It did not reach the configured thirty-second request timeout. The same payload succeeded in the sequential and fresh-connection profiles.

Runtime: Python 3.12.16, OpenSSL **3.5.9**, HTTPX **0.28.1**, HTTPcore **1.0.9**, AnyIO **4.16.0**, on the current macOS host. No HTTP(S)/ALL proxy or SSL_CERT_FILE/SSL_CERT_DIR environment variables were set. TLS certificate verification remained enabled in every profile. This does not exclude other network intermediaries.

## Interpretation and remaining uncertainty

OpenSSL's [record-layer implementation](https://github.com/openssl/openssl/blob/openssl-3.5.0/ssl/record/rec_layer_s3.c#L797-L853) maps a received fatal TLS alert into this alert-reason family. TLS defines `bad_record_mac` as failure to decrypt/authenticate a received record. The inference is that our TLS peer reported a record-integrity failure on this connection; this is more specific than a plain EOF or socket reset. The legacy `SSLV3` error-name prefix does not establish the negotiated protocol version, which this probe did not record. [TLS alert semantics, RFC 8446 §6.2](https://datatracker.ietf.org/doc/html/rfc8446#section-6.2)

The originating defect remains unresolved. Possibilities include client TLS/connection state, network-path corruption, or the remote TLS endpoint. This evidence does not identify Jev's model backend as the source, and it does not determine whether model processing began before the failure. A reused connection is an observed condition, not an established cause.

The earlier pilot's 38 failed **queries** out of 650 are not a Jev availability estimate: each query spans several upstream calls and aborts on one failure. Its traces contain 6,601 successful calls, 38 confirmed transport errors, and 102 cancelled sibling batches whose transmission/completion is uncertain. The new 299/300 successes measure this short client → OpenRouter request sample, not long-term service availability or an SLA.

Useful follow-up is a longer interleaved pooled/fresh comparison and a controlled comparison on the intended Linux deployment host, with the same payloads and package versions. Correlate the recorded UTC timestamp and TLS alert with remote endpoint diagnostics if available. Keep retries and duplicate-billing risks explicit when measuring recovery. No network-policy mitigation has been selected from this one event.

## Follow-up trace and client-lifecycle audit — 2026-11-11

Re-read the retained request records and probe/replay/service code in response to the user's connection-reuse and fork/thread-sharing hypothesis. No new live requests were sent.

| Profile | In-flight requests | New TCP connections / completed TLS handshakes | MAC alerts |
| --- | ---: | ---: | ---: |
| Pooled sequential | 1 | 1 / 1 across 100 requests | 0 |
| Pooled four | 4 | 4 / 4 across 100 requests | 1 |
| Fresh four | 4 | 100 / 100 across 100 requests | 0 |
| Fresh sequential | 1 | Not run | Unknown |

The fresh arm's lack of failures is supported by a new TCP connection and completed TLS handshake for every request, rather than inferred only from `max_keepalive_connections=0`. That arm still shared one AsyncClient across its tasks; fresh sockets and fresh client instances are different conditions. The exact combination of one in-flight request and no connection reuse was not tested. The earlier 38 pilot failures lack enough instrumentation to classify their connection lifecycle or assign the captured alert to all of them.

The inspected probe schedules HTTP requests as asyncio tasks on one event loop, including in the four-in-flight profiles. Four concurrent requests does not mean four TLS-I/O worker threads. There is no application fork/thread-executor path sharing the client in the probe, recovery replay, or retrieval code. The service constructs its client inside worker lifespan and starts one Uvicorn worker. This review finds no evidence for an inherited open client socket or cross-thread client misuse; it does not identify remote endpoint internals or exclude a transport/library defect. Python documents [event-loop task execution](https://docs.python.org/3.12/library/asyncio-dev.html#concurrency-and-multithreading), and HTTPX supports [sharing AsyncClient between tasks](https://www.python-httpx.org/api/#asyncclient).

The one additional failed recovery attempt recorded `connection.connect_tcp.started` followed by `connection.connect_tcp.failed`, with HTTPX/HTTPcore ConnectError and no SSL reason or TLS-start event. That failure is not another observed MAC alert.

The next useful experiment is the missing fresh/sequential arm followed by an interleaved repeat of all four concurrency/reuse combinations, retaining existing request hashes and recording process/thread and connection-lifecycle identifiers without credentials or payloads. Reconcile billing and set a run reserve before sending paid probes. A longer controlled sample is needed before selecting a pooling policy; these results make reuse a plausible lead, not an established cause.

## Reuse and throughput policy — 2026-11-11

The user prefers retaining connection reuse for throughput. The service already does so, with bounded retries. The pooled-four probe capped the pool at four connections and created four TCP/TLS connections across its 100 requests. HTTPcore's HTTP/1.1 connection claims its ACTIVE state under a lock, preventing intentional concurrent exchanges on one socket. The probe submitted waves of four and waited for each wave to complete; it was not a continuously saturated throughput benchmark.

A received MAC alert reports failure at the TLS peer's record-decryption/authentication step. A possible alternative to client-side state misuse is incorrect read-key/record-sequence state at the remote TLS terminator; the alert alone cannot identify which side's implementation caused the mismatch. This is a hypothesis, not a diagnosed server defect. TLS record protection depends on the expected per-connection cryptographic state, as described in [RFC 8446 Sections 5.2–5.3](https://datatracker.ietf.org/doc/html/rfc8446#section-5.2).

For the captured response-header failure, pinned HTTPcore 1.0.9 runs exception cleanup and closes the incomplete HTTP/1.1 connection; its pool removes closed connections when assigning requests. Other healthy connections remain available. Our adapter retries the failed judgment request within its attempt/deadline limits, releasing the service's upstream permit during backoff. The policy is failed-connection replacement/request retry, not process restart. See the pinned [HTTP/1.1 implementation](https://github.com/encode/httpcore/blob/1.0.9/httpcore/_async/http11.py) and [pool implementation](https://github.com/encode/httpcore/blob/1.0.9/httpcore/_async/connection_pool.py).

Occasional reconnects/retries can plausibly cost less than establishing TLS for every request. The probe disabled retries and performed billing reconciliation between some waves, so it does not establish retry-inclusive service throughput or a long-term 1% failure probability. A follow-up comparison should measure successful searches per second, p50/p95/p99 latency including backoff/reconnects, and cost per successful search while preserving pooling as the normal service configuration.

## Cost and retained evidence

Probe accounted spend: **USD 0.149958732**. Total against the original USD 4 allowance: **USD 3.652243980**, including M4 development and this probe. The one-shot probe enforced a USD 0.30 probe threshold and USD 3.90 cumulative operational threshold, leaving reserves for in-flight work. Final cumulative-key usage was checked at **2026-11-06T21:37:00.629506+00:00**. Failed-call per-request billing remains unknown; cumulative usage was reconciled rather than treating that request as free.

Ignored local artifacts: `runs/transport-diagnostics-2026-11-06/manifest.json`, `requests.jsonl`, `billing.jsonl`, `report.json`, `console.jsonl`, `probe.py`, hash-verified adapter/navigator snapshots in `source-at-probe/`, and `artifact-index.json`. The manifest preserves selected request hashes/bytes, runtime/package versions, environment-variable presence, policy, and code hashes. The probe retains detailed records without raw corpus text or credentials. The subsequent retry-wait cancellation regression does not change the one-attempt probe's execution path.

OWASP information-disclosure risk applies to diagnostic records: never enable raw header/body or exception-message dumps to investigate this. Structured fields exclude those values, but request IDs, timings, sizes, and context hashes still belong in protected operator artifacts. Credential/key limits, TLS verification, and existing resource controls remain necessary.
