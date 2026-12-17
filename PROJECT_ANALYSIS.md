# KESHAV project review

Reviewed revision `54ea017` on Python 3.12.7, Windows. The repository has 163 tracked entries. This review covers the Python runtime, local tests, packaging, deployment configuration and the relationship between implementation and documented claims. No production deployment or live certification was performed.

## Executive assessment

The analyzer is useful for prioritizing one dependency from upstream task assessments. Its decisions are easy to inspect. The largest risk is that the service can report approval or execution when a downstream system has supplied no positive confirmation. Resolve that before using the API as an authoritative execution record.

## How a request moves through the service

| Component | Responsibility | Important detail |
|---|---|---|
| [FastAPI](api.py) | Accept JSON, check size and content type, dispatch blocking work to a thread pool | Default body limit is 1 MiB. The endpoint checks actual size after framework parsing. |
| [Analyzer](analyzer/analyze_blockage.py) | Validate IDs and list structure, coordinate four analysis steps | The caller provides validity and impact. KESHAV does not compute either from the graph. |
| [InsightFlow](tantra/insightflow.py) | Record analysis events and optionally forward them in a daemon thread | Emission precedes downstream decisions. An analysis event alone cannot prove execution. |
| [RAJYA](tantra/rajya.py) | Check trace continuity and optionally request external validation | Constructs an adapter payload and returns the original analysis after acceptance. |
| [Sarathi](tantra/sarathi.py) | Request enforcement or construct a local action | External result checks trace identity. Local fallback sets enforced to true. |
| [Core](tantra/core.py) | Submit action text to an external service or simulate execution | A parsed response is wrapped with executed set to true. |
| [Bucket](tantra/bucket.py) | Attempt remote persistence and index results locally by trace | The in-memory store holds up to 50,000 traces per process. Reusing a trace replaces its local value. |

### HTTP surface

| Method and route | Behavior |
|---|---|
| POST `/analyze` | Runs the full [pipeline](tantra/pipeline.py), including possible external effects. Returns only the analysis on success. |
| POST `/api/v1/rajya/validate` and `/rajya/consume` | Accept precomputed output, skip analysis and InsightFlow, then call RAJYA, Sarathi, Core and Bucket. Both aliases can trigger execution. |
| GET `/health` | Static liveness response. Dependencies are unchecked. |
| GET `/metrics` and `/metrics/json` | Prometheus text and JSON snapshots from the responding process. |

Calling the validation endpoint after a successful analysis can submit the same action twice. No shared deduplication check precedes Core. Separate analysis, validation and execution in the public contract or clearly document side effects and require an idempotency key.

### Decision rules

1. [Detection](analyzer/blocked_task_detector.py) sorts IDs with falsy validity. Missing validity defaults to true.
2. [Tracing](analyzer/root_cause_tracer.py) starts with the alphabetically first unsatisfied dependency. An unknown ID can itself be the root. With no unsatisfied dependency the blocked task identifies itself. Deeper traversal tracks visited nodes to terminate cycles and returns the last invalid node encountered. A branch with several causes therefore yields one representative.
3. [Ranking](analyzer/bottleneck_detector.py) chooses the blocked task with highest supplied impact, breaking ties by ascending task ID. Missing scores default to zero.
4. [Action generation](analyzer/action_generator.py) emits one unblock signal for the chosen root. The internal estimated unblock count is omitted from the HTTP result.
5. [Formatting](analyzer/output_structurer.py) assigns LOW below 3, MEDIUM from 3 to below 10 and HIGH from 10. The score belongs to the bottleneck, which can differ from the root. Current UTC time varies between replays.

With [sample_input.json](sample_input.json), T1 and T2 are blocked. T1 scores 10 and T2 scores 4. The observed response identified T1, emitted `UNBLOCK_DEPENDENCY:T1` and returned HIGH. T3 stayed valid because the upstream constraint says so. Replaying identical input can reproduce the decision fields while changing the timestamp and repeating external effects.

## Findings and recommended fixes

### Priority 1 — execution integrity

| Evidence | Consequence | Acceptance criterion |
|---|---|---|
| [API lines 201–236](api.py#L201) and [RAJYA](tantra/rajya.py#L34) accept minimal input. With integrations disabled, a trace ID alone received HTTP 200 and EXECUTION_APPROVED. The adapter maps every signal except HALT, BLOCK and DENY to ALLOW. | Missing and unknown decisions can proceed. No caller authentication dependency is visible in the app. Gateway controls are unknown. | Require a typed, authenticated upstream result and an explicit permitted decision. Invalid input must produce zero Core and Bucket calls. |
| [Sarathi](tantra/sarathi.py#L68) checks the trace and [Core](tantra/core.py#L72) proceeds without checking enforcement. A mocked negative enforcement result yielded HTTP 200. | A negative decision can reach execution. | Validate the verdict, required action, trace and execution identity before calling Core. Reject negative or ambiguous results. |
| External integrations default on while strict flags default off. Several transport failures fall back to local success. [Core](tantra/core.py#L50) also marks a parsed response executed without checking business status. | An outage, queued task or failed action can look complete. | Distinguish simulation, accepted, executed, failed and unknown outcomes. Test unavailable services, mismatched IDs, rejected responses and pending jobs. |
| [Pipeline](tantra/pipeline.py#L56) runs Core before Bucket. Bucket exceptions escape its failure wrapper. | A write failure after execution leaves an ambiguous result. A retry can repeat the action. | Persist an execution key and state, reconcile uncertain results and retry persistence independently. Test two concurrent submissions and a lost acknowledgment. |

### Priority 2 — correctness and observability

* **Input contract.** [Validation](analyzer/analyze_blockage.py#L35) permits explicit null collections, unchecked nested types, duplicate IDs and blank strings. A null tasks field produced HTTP 500 locally. Use typed nested request models, define omission versus null, require real booleans and finite numeric impact, and specify duplicate handling. Preserve missing dependency IDs if they represent legitimate external blockers.
* **Failure contract.** [API line 151](api.py#L151) returns the analysis body on downstream failure. Mocking RAJYA rejection produced HTTP 400 with the same decision fields as success. Return a stable failure object with trace, failed stage, reason and retry guidance. Separate invalid input, policy rejection and service unavailability. Keep internal exception details in logs.
* **Metrics arithmetic.** [metrics.py](metrics.py#L30) increments request count only for successes, then subtracts errors again. One success and one failure report 0% instead of 50%. An all-error window reports 100%. Count all completions once, include early HTTP errors, and test mixed and all-error traffic. The Prometheus 0.5 quantile currently contains the mean. Compute the median or export a histogram.
* **Capacity.** Tracing can revisit the same chain once per blocked task, yielding quadratic work on long chains. Benchmark long chains, fan-out and cycles before caching traversal results. Bucket holds a lock during remote I/O. InsightFlow retains 10,000 events but creates a thread per live emission. Metrics retain unique trace IDs indefinitely. Bound queues and retention, and measure slow-service behavior under concurrency.
* **Configuration.** [.env.example](.env.example) lists only host, port, debug and body size. Document every integration URL, live flag and strict flag. [InsightFlow](tantra/insightflow.py#L24) includes a literal API key fallback. Remove the fallback and check whether the value needs rotation. Its validity was not tested.

### Priority 3 — delivery and maintainability

* [Docker](Dockerfile) runs four workers and [Kubernetes](k8s-deployment.yaml) declares three replicas. Local stores, hash state, counters and locks are process-specific. Aggregate telemetry across workers and use shared durable state for cross-request guarantees. Give readiness its own semantics before relying on the current health probes.
* [CI/CD](.github/workflows/cicd.yml) validates Compose, builds an image and deploys over SSH. The workflow lacks the pytest, coverage, lint and typing checks available in the [Makefile](Makefile). Add them before publishing. Configure trusted SSH host keys in place of disabled host verification.
* [Packaging](pyproject.toml) discovers analyzer and tantra packages. Explicitly include top-level api and metrics modules in the wheel and give the console script a zero-argument server launcher. The current entry points directly to an ASGI application. Declare the test client's HTTP dependency and smoke-test an installed wheel outside the checkout.
* The [README](README.md) endpoint table omits validation and metrics. Update it and the [tutorial](API_TUTORIAL.md) with execution effects, local-only settings, exact error bodies and retry semantics. Treat proof scripts, certification reports, capability documents and review packets as historical evidence until reproduced against a recorded revision and configuration. Sarathi and both intake entries are Git links without a tracked .gitmodules file. Their independent implementations were outside this review.

## Verification record

| Check | Result |
|---|---|
| Default pytest suite under tests/ | 123 passed, two warnings |
| Coverage including analyzer, tantra, api and metrics | 411 of 569 statements, 72.23%. API 46%, metrics 33%, Bucket 58%. |
| Offline configured coverage for analyzer and tantra | 280 of 396 statements, 70.71%. All 123 tests passed. |
| FastAPI TestClient with external calls disabled and selected downstream mocks | Sample success, null collection failure, incomplete approval, RAJYA rejection body and negative enforcement behavior reproduced |

Both coverage runs failed the configured 90% threshold. Their scopes and integration settings differ. The initial test runs used environment defaults, so adapters could attempt outbound calls. No successful remote delivery was verified. The root live scripts, Docker image, deployed infrastructure and independent external services were not validated.

### Reproduce the offline suite in PowerShell

Set these process variables before importing the service in an environment with the project and test dependencies installed.

```powershell
$env:RAJYA_LIVE_VALIDATION = 'false'
$env:SARATHI_LIVE_ENFORCEMENT = 'false'
$env:CORE_LIVE_INTEGRATION = 'false'
$env:BUCKET_LIVE_INTEGRATION = 'false'
$env:INSIGHTFLOW_LIVE_INTEGRATION = 'false'
python -m pytest tests -q --cov --cov-report=term
```

Start the next test cycle with negative decisions, timeout handling and safe retries. Assert response contents and exactly which downstream calls occurred. Then cover malformed inputs, metrics arithmetic, multi-worker behavior and deployment smoke tests.
