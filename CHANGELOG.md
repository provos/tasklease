# Changelog

User-visible changes and required operator actions are recorded here.
Release preparation and verification are documented in
[the release guide](docs/releasing.md).

## [Unreleased]

## [0.8.0] - 2026-12-08

### Added

- Distinct poller renewal liveness (`Poller.last_renewed_at`) and live parked
  waiter reporting (`Poller.active`, `TopicSummary.active_waiters`,
  `SnapshotTopic.active_waiters`). `Renew` by the task's owning identity records
  exact renewal timestamps for the task's recorded `(identity, worker)` without
  mutating `last_polled_at`, and poller retention uses the newer of
  `last_polled_at` and `last_renewed_at`. Monitor health aggregation now merges
  multi-topic pollers independently, recognizes active parked waiters, and keeps
  renewing workers healthy on truncated (>100-task) queues.
- In-place identity editing via `POST /v1/identity.update`,
  `Client.identity_update`, `tl identity update NAME`, and
  `FakeBoard.update_identity`. Edits `domains`, `scopes` (atomic full
  `{create, own, read}` replacement with `<glob>/error` expansion), and/or
  `operator` without rotating tokens or losing `created_at`/`last_seen_at`, and
  immediately invalidates the handling Worker isolate's token cache on
  `identity.update`, `identity.revoke`, and `identity.rotate`.

- `tl prune` now supports `--dry-run` to preview matching tasks per topic
  without deleting, checks `max(created_at, lease_until)` so never-owned tasks
  are not pruned 5 seconds early, fences deletions against the lease observed
  during listing (`min(cutoff, lease_until + 1)`), skips server-held tasks and
  empty/fresh topics, and stops paginating once `created_at` reaches the cutoff.
- `tl monitor` collapses empty quiet secondary topics (no tasks, no parked
  waiters, no live poller) behind an expandable toggle, scopes reply-topic
  classification by domain so declared work queues stay visible across domains,
  and uses neutral status text
  (`No longer on the board; no local reply received`) for pending requests that
  have left the board.

### Fixed

- Automatic daily pruning during `Store.drain()`, `Store.poll()`,
  `Store.watch()`, and `Store.wait()` now sweeps expired (>7d) records across
  all local agents once per UTC day via a root-level marker (honoring `0.7.1`'s
  per-agent daily claim marker, leaving empty directories and `agent.json`
  metadata intact, and staying outside a timed `wait()`'s first poll),
  preventing replies from dead ephemeral agent sessions from accumulating
  indefinitely in `tl monitor`'s Inbox. `tl inbox --all` opens stores with
  `initialize=False`; `Store.prune_all()` and `tl inbox --all --prune` also
  open stores with `initialize=False` and clean expired root prune markers and
  abandoned root publication temporaries.

### Compatibility and deployment

- `0.7.x` Python clients and `tl monitor` work unchanged against a `0.8.0`
  service, and the `0.8.0` monitor defensively handles `0.7.x` snapshots missing
  the new fields. External strict JSON-Schema validators pinned to `0.7.x`
  (`additionalProperties: false`) should update to the `0.8.0` schemas.
- Upgrading the Domain Durable Object automatically applies schema migration
  version 6 → 7 (`pollers.last_renewed_at` column and partial index).
- Deploy the bundled 0.8.0 Worker to use `tl identity update`, see active
  waiters, and track poller renewals. Existing requesters, workers, and
  monitors can continue using the earlier service during the upgrade.

## [0.7.1] - 2026-11-22

### Added

- `Store.poll`, `Store.drain` and a new `Store.watch` accept 1 to 16 distinct
  topics (using 0.6.0 multi-topic `Own`), durably saving every reply locally
  before deleting the server copy. `DrainResult.replies` exposes saved replies
  in arrival order while preserving `DrainResult(saved, poll_again)` equality.
- `tl inbox watch --topic ...` watches 1 to 16 inbox topics in `--stream`
  (NDJSON, default) or `--once` (JSON batch) mode, emitting each saved reply
  before claiming the next. `tl inbox stop` stops a running watcher cleanly
  without contending with `tl worker stop`.
- `Client` reloads file-backed identity tokens on `401 unauthenticated` and
  retries at most once per call when the token file's contents changed,
  recomputing long-poll `Own` waits and bounding reload lock waits within the
  caller's timeout budget.
- Named config profiles under `[profiles.<name>]` selected with `--profile` or
  `TL_PROFILE`, inheriting top-level settings and overriding per-profile keys,
  token files and `[worker]` tables.
- `tl queue TOPIC [--domain DOMAIN] [--limit N]` inspects a topic's available,
  held and lapsed tasks alongside recent pollers.

### Fixed

- Default Windows config path passes `appauthor=False` so fresh installs use
  `%LOCALAPPDATA%\tasklease\config.toml` instead of doubling
  `tasklease\tasklease`. `load_config` falls back to the legacy folder with a
  warning when a legacy `config.toml` or token-only `token` file exists and the
  new path does not. `Store.default_root()` stays on
  `user_data_path("tasklease")` so mixed-version Windows workers and stop files
  remain compatible across upgrades.

### Compatibility and deployment

- The 0.7.1 client works with the 0.7.0 service. Multi-topic inbox watching
  uses the `Own` support introduced in service 0.6.0. Single-topic inbox
  watching continues to send the existing `topic` field.
- The bundled 0.7.1 Worker has the same protocol and storage schema as 0.7.0.
  A service upgrade is optional. Existing 0.7.0 requesters and workers can
  continue running while the Worker is upgraded with `tl service deploy`.

## [0.7.0] - 2026-11-19

### Added

- `tl monitor` opens an **All topics** view with a shared scale for average
  initial queue wait and time from first claim to completion. Both durations
  describe the same completed tasks. The view shows the live backlog, oldest
  waiting task and how many completions were measured. Select a topic to open
  its hourly charts.

### Compatibility and deployment

- Deploy the bundled 0.7.0 Worker with `tl service deploy` to collect the
  paired timings. The storage migration preserves queued tasks, leases,
  credentials and hourly statistics. Earlier hours keep their existing
  statistics. Paired timings accumulate as tasks complete after the upgrade.
- Existing 0.6.0 requesters and workers can keep running through the upgrade.
  The new monitor can use a 0.6.0 service for live backlog and hourly charts
  while the paired chart awaits measurements from the updated Worker.

## [0.6.0] - 2026-11-17

### Added

- `Own` can lease the oldest available task across 1–16 topics in one domain.
  A worker can serve all of them with one long poll. Set `[worker].topics` or
  repeat `tl worker --topic`. Deploy the updated service before enabling
  multi-topic workers. Existing clients that send `topic` can continue running
  through the service upgrade. Sending `topics` requires the updated service
  even for a one-item list. The upgrade preserves queued tasks, leases,
  identities and local Store records.

## [0.5.0] - 2026-11-15

### Added

- Optional UUIDv7 `idempotency_key` on Create, `Store.submit` and
  `tl request --idempotency-key`. Reusing a key within seven days recovers the
  first accepted origin, including after cancellation or completion, without
  creating another task. Keys are scoped by domain and creator;
  `tasklease.names.new_idempotency_key()` generates them on Python 3.12+.
- Required server-carried `origin_id` on tasks and summaries. Create mints it,
  Own and Renew preserve it, and Consume carries it onto every successor.
  Request/reply correlation no longer trusts `data.request_id`, including
  replies bounced through a legitimate worker (Issue #17).
- `cancel {domain, topic, origin_id}` and `Client.cancel` cancel the initial
  task while queued, held or lapsed. Creators need no own scope; operators
  retain their domain override. Consume successors cannot be cancelled by
  this operation. `tl cancel --origin-id` supports saved requests and direct
  `--topic`/`--domain` operation without a Store.
- `LeaseEvent.reason` and `LeaseEvent.revoked` distinguish server rejection
  from local lease expiry; the first loss transition wins. Existing handlers
  accepting `threading.Event` remain compatible.
- `SubmissionError.origin_id` exposes a successfully created origin when its
  local request record cannot be saved.
- Conflicting replies are archived before acknowledgement and exposed by
  `inbox()` with `duplicate: true`; the monitor labels them Duplicate. Stable
  content fingerprints prevent repeated delivery from multiplying archive files.

### Changed

- Store calls Create before publishing its local request. Request and reply
  files use `<origin_id>.json`; reply matching is independent of metadata
  retention. `ReplyRecord.matched` reports current local request existence.
- The monitor joins pending requests by origin across Own rotations, checks
  the work topic's error queue, and labels unmatched inbox entries.

### Fixed

- Store publication uses short temporary filenames so duplicate replies can
  be archived near the Windows path-length limit.

### Breaking changes and deployment

- The 0.5.0 package requires the 0.5.0 service. Use the coordinated upgrade
  procedure in [releasing.md](docs/releasing.md#upgrade-from-04x-to-050): drain
  old work, stop old processes, deploy the service, reset old Store roots,
  and upgrade clients and profiles together before restarting.
- Remove caller-supplied request IDs, `--request-id`, `--resend`,
  `Store.resend`, `submission_unknown`, sidecars and unmatched directories.
  Use the returned `origin_id` and `tl wait --origin-id`. An uncertain Create
  leaves no local record; reuse its idempotency key within seven days for
  recovery. A retry without a key creates independent work.
- Each Store selects one answer per origin for `reply()`/`wait()`. Other
  distinct reply content is retained as inbox observations, without promising
  one record per successor lineage. Migration backfills old server tasks with
  their current ID as origin and leaves them ineligible for initial-task
  cancellation.

## [0.4.1] - 2026-11-12

### Added

- `Store.poll(client, domain, reply_topic, *, wait_seconds=30)` drains like
  `Store.drain`, holding the first Own on the server, for a caller that
  drains a topic in its own loop (an inbox listener). It returns a
  `DrainResult` of the saved count and `poll_again`: true after replies or a
  held wait, false after an immediate empty, including a refused wait, so the
  caller sleeps its interval rather than polling again at once.
  `Store.drain` is unchanged.

### Compatibility and deployment

- No service upgrade is required: `Store.poll` uses 0.4.0's long-poll Own.
  Against a service older than 0.4.0, a positive `wait_seconds` raises
  `WaitUnsupported` as `Store.wait` does; `wait_seconds=0` works with any
  service. Protocol `/v1/`, the CLI and existing Python APIs are unchanged.
  The bundled service reports version `0.4.1` and is otherwise the 0.4.0
  service.

## [0.4.0] - 2026-11-12

### Added

- `Own` accepts an optional `wait_seconds` from 0 to 30. With a positive
  value, a poll holds the request until a task is available in the topic or
  the wait ends, returning the task or `empty`. A worker that is idle picks
  up new work within a round trip instead of waiting for its next poll.
- `tl worker` and `WorkerLoop.run()` long-poll by default with a 30-second
  wait. Configure it with the `[worker] wait_seconds` setting, `--wait-seconds`
  or `WorkerLoop(wait_seconds=...)`; `0` or `off` restores immediate polling.
  Time a poll spends waiting counts toward `poll_interval`, so a worker
  configured to poll every 600 seconds still sends one Own about every 600
  seconds. `WorkerLoop.step()` polls at once unless called with
  `step(wait_seconds=...)`, and `tl worker --once` and a `WorkerLoop.run()`
  whose capacity is a real lock also poll at once, so an idle wait never
  holds a machine lock. `tl request --wait`, `tl wait` and the durable
  requester also wait on the server, so a reply is seen within about a second
  instead of after backoff; set the top-level `wait_seconds` setting or pass
  `--wait-seconds` to change it.
- When a long-polled Own cannot hold its wait (the topic already has the
  maximum number of waiters, a deployment ends the wait before any claim, or
  the wait loses every claim race it is allowed), it answers `empty` with
  `"wait_refused": true` in its error object; the Python client exposes it
  as `Empty.wait_refused`, and `WorkerLoop` and the requester sleep their
  whole poll interval instead of polling again straight away.
- `FakeBoard(max_waiters=...)` limits held long polls per topic, so offline
  tests can reach `wait_refused`; `0` refuses every wait.
- A worker stopped (`tl worker stop`, a first signal, or `stop.set()`) while
  its Own is held does not start a task that Own returns. It renews the task
  for one second so another worker can own it almost at once, and exits.

### Changed

- `Store.wait`, and so `tl request --wait` and `tl wait`, retries a transport
  failure with backoff instead of failing at once, so a service deployment
  during a long wait does not end it. Failures that persist for five minutes
  still raise.
- `Client.version()` accepts a per-call `timeout` cap.

### Compatibility and deployment

- Long-polling clients require service version 0.4.0 or later. An older
  service rejects the new Own field with `invalid`; no automatic downgrade is
  attempted. The client then raises `tasklease.errors.WaitUnsupported` (an
  `Invalid`), whose message names the service's reported version and the
  opt-out, and the CLI prints it. Upgrade the service first, or set
  `wait_seconds = 0` on older services: in the `[worker]` table for workers,
  and at the top level for `tl request` and `tl wait`. Existing clients and
  protocol `/v1/` requests without the field behave exactly as before.
- A held poll keeps a Durable Object resident and so bills compute duration
  for that time. Request counts for a 30-second wait match a 30-second short
  poll; a client that polls deliberately rarely should set `wait_seconds = 0`.
- Held waiters are in memory and bounded per topic and per identity within a
  topic. A deployment or eviction ends them with an unheld `empty`, so clients
  poll again; no task state depends on them.
- Upgrade the service before its clients: a 0.4.0 `tl worker` or requester
  long-polls by default and so needs a 0.4.0 service. Upgrading the service
  from 0.2.0 or 0.3.0 keeps tasks, identities and statistics; the stored data
  format is unchanged. Python APIs keep their signatures; the new parameters
  are optional. The bundled service reports version `0.4.0`.

## [0.3.0] - 2026-11-10

### Changed

- `tl topic declare TOPIC` selects its domain from `--domain`, `TL_DOMAIN` or
  the config's `domain`, in that order; the positional domain argument is removed.
- POSIX identity token files must have no group or other permission bits.
  Files such as mode `0644` are rejected with an instruction to use `chmod 600`.

### Fixed

- Document operator identity issuance, client config locations and token modes,
  topic declarations, scoped machine identities and error-topic operations.
  CLI config help, including service commands, now shows the platform's default
  config path. Token-permission errors explain the default token-file location.
- Validate explicit domains locally in commands using the shared domain resolver.
  Topic declaration uses one configuration snapshot for domain and connection
  settings.

### Compatibility and deployment

- The CLI syntax and POSIX token-file checks are breaking changes. Replace
  `tl topic declare DOMAIN TOPIC` with `tl topic declare TOPIC --domain DOMAIN`,
  or configure the domain. On macOS/Linux, run `chmod 600` on identity token files
  that permit group or other access before using them.
- Python APIs and protocol `/v1/` are unchanged. The `0.3.0` client works with
  existing `0.1.0` and `0.2.0` services; no service upgrade is required. The bundled
  service reports version `0.3.0`.

## [0.2.0] - 2026-11-09

### Added

- Public typed `tasklease.testing.FakeBoard`: a thread-safe, single-domain
  in-process service with scoped identities, injectable time, real clients,
  lease controls, state snapshots and offline blob transfers. Shared
  conformance tests run against both this board and the local Worker.
- `tasklease.blobs.upload_file` and `download_file`, with streaming SHA-256,
  separate transfer clients, size checks and partial-download cleanup.
  `UploadedBlob` carries the key, size and digest; `BlobTransferError` covers
  signing, transfer, integrity and filesystem failures.
- Optional `total_timeout` budgets hashing, signing and blob transfer, with
  cooperative monotonic deadline checks and capped HTTP phase timeouts.
  Blocking calls and HTTPX response-header reads cannot be interrupted;
  hard cutoffs require process supervision.
  Transfer errors retain safe HTTP status, timeout and filesystem reasons.
- `FakeBoard.blob_transport()`, `blob_base_url`, immutable `put_grants`
  snapshots and `overwrite_blob()` support transfer fault and corruption tests.
- `WorkerControl(..., on_second_signal=cleanup)` runs an optional fast cleanup
  callback once before forced exit, including when the callback raises.
- Public `tasklease.names.is_request_id`, `is_task_id`, `is_topic_glob` and
  `topic_matches` predicates for requester-compatible IDs, fencing IDs and
  the Worker's scope glob syntax and matching semantics.

### Fixed

- Correct the documented `WorkerLoop` constructor to include its domain.
- Blob downloads reject encoded responses already decoded by a transport
  wrapper, preserving stored-byte verification. Blob signing failures retain
  their typed API error as the cause of `BlobTransferError`.

### Compatibility and deployment

- `0.2.0` adds compatible Python APIs and retains protocol
  `/v1/`. Existing `0.1.0` services work with these APIs; no service upgrade
  is required. The bundled service reports the package's new version.
- The testing service and transfer helpers ship in the main wheel with no
  additional runtime dependencies. Offline fake-only tests need no Node.js,
  Wrangler, credentials or network access. Real presigned R2 transfers use
  the deployed service and its configured bucket.

## [0.1.0] - 2026-11-08

Initial release.

### Added

- Task service on Cloudflare Workers with SQLite Durable Objects, scoped
  machine identities, leases, atomic task completion and successor creation,
  and signed R2 blob uploads and downloads.
- Typed Python client and durable requester with local request/reply storage,
  explicit resend and inbox management.
- Python worker runtime with capacity reservation, lease renewal, deadlines,
  failure replies and graceful shutdown. A handler replies to a request or
  posts a pipeline's next stages; `reply_topic` is an optional field of the
  task data, and a failure without one goes to the topic's error topic.
- `tl` CLI for service deployment, upgrades, identity and task administration,
  requesters, workers and a local Svelte dashboard.
- Bundled dashboard, Worker and startup templates for Linux, macOS and Windows;
  wheel and sdist installation and normal runtime use do not require Node.js.
- Apache-2.0 licensing and package metadata with installation and deployment
  instructions, plus third-party license notices for the bundled assets.

### Compatibility and deployment

- Python 3.12 or newer is required. Deploying the bundled service also requires
  Node.js and uses the pinned Wrangler version in the bundle.
- The service uses protocol `/v1/`; its service version follows the Python
  package version.
- New installations must deploy the bundled service with `tl service deploy`
  before configuring requesters and workers. For upgrades from prerelease
  builds, preserve the existing service configuration and credentials and
  follow the tested upgrade path in the release guide.
