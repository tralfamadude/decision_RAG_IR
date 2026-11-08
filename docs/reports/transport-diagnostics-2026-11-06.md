# Transport diagnostics — 2026-11-06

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

## Cost and retained evidence

Probe accounted spend: **USD 0.149958732**. Total against the original USD 4 allowance: **USD 3.652243980**, including M4 development and this probe. The one-shot probe enforced a USD 0.30 probe threshold and USD 3.90 cumulative operational threshold, leaving reserves for in-flight work. Final cumulative-key usage was checked at **2026-11-06T21:37:00.629506+00:00**. Failed-call per-request billing remains unknown; cumulative usage was reconciled rather than treating that request as free.

Ignored local artifacts: `runs/transport-diagnostics-2026-11-06/manifest.json`, `requests.jsonl`, `billing.jsonl`, `report.json`, `console.jsonl`, `probe.py`, hash-verified adapter/navigator snapshots in `source-at-probe/`, and `artifact-index.json`. The manifest preserves selected request hashes/bytes, runtime/package versions, environment-variable presence, policy, and code hashes. The probe retains detailed records without raw corpus text or credentials. The subsequent retry-wait cancellation regression does not change the one-attempt probe's execution path.

OWASP information-disclosure risk applies to diagnostic records: never enable raw header/body or exception-message dumps to investigate this. Structured fields exclude those values, but request IDs, timings, sizes, and context hashes still belong in protected operator artifacts. Credential/key limits, TLS verification, and existing resource controls remain necessary.
