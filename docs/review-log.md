# Implementation review log

This log records phase gates, findings, dispositions, checks and material
limitations. An independent review uses a new `gpt-6-astra` agent at `high`
effort with no inherited implementation conversation. Reviewers inspect the
requirements, code and tests directly and make no edits.

## Phase 1 — contract and foundations

Status: accepted; simplify and independent Astra high review gates passed.

- Baseline: `b09f705`.
- Working branch: `codex/implement-tasklease`.
- Ownership: protocol/codegen, TS/tooling, Python/tooling in parallel;
  supervisor owns integration and this log.
- Clarification: list operations use named arrays inside the common success
  object; see implementation checklist.
- Environment: Node 24.13.1 and uv 0.12.8 available. The npm safety wrapper
  initially failed to bind its local scanner socket in the sandbox; package
  operations may need sandbox escalation. No safety checks have been disabled.
- Simplify: three independent review-only passes (reuse, quality, efficiency)
  found no material simplification or confirmed defect. Quality recommended
  exercising compiled validators in Workers, which was added and passed.
- Independent Astra high review (`phase1_astra`, fresh `gpt-6-astra`, high):
  independently reran the full checks and monitor build. Found P2 empty TS
  request interfaces accepting primitives/arrays and P3 root Node engines
  including unsupported Node releases. Supervisor independently reproduced
  both against the compiler and installed package metadata. Closed-object
  codegen now emits `Record<string, never>` with positive and nine negative
  assignment fixtures; Node range is now `^22.12.0 || >=24`, including lockfile
  metadata. Focused Astra high re-review independently reproduced rejection of
  invalid assignments, verified engines, passed codegen/examples/strict TS,
  and found both issues resolved with no new material findings.
- Verification: supervisor `make check` passed (208 examples against both
  schema and standalone validators; 211 Python tests; strict TS/mypy,
  Ruff/ESLint/Prettier and Svelte checks). Final codegen drift/type fixtures
  passed. Worker dry-run and monitor production build passed. After adding the
  runtime validator check, strict TS and all three Workers-runtime tests passed.
- Platform references retrieved for implementation:
  [SQLite transactionSync](https://developers.cloudflare.com/durable-objects/api/sqlite-storage-api/),
  [current Vitest plugin setup](https://developers.cloudflare.com/workers/testing/vitest-integration/write-your-first-test/),
  [DO runtime tests](https://developers.cloudflare.com/durable-objects/examples/testing-with-durable-objects/),
  [R2 presigned URLs](https://developers.cloudflare.com/r2/api/s3/presigned-urls/).
- Cloudflare account/token and R2 credential environment variables are unset;
  an existing Wrangler login has not yet been checked. Live acceptance remains
  pending.

## Phase 2 — service

Status: accepted; simplify and independent Astra high review gates passed.

- Scope: DomainObject operations, registry/auth/scopes/router, R2 signing,
  statistics and alarms, plus runtime behavioral tests.
- Implementation discovered that standalone `.`/`..` domains normalize away
  in S3 URLs. User directed that these complete domain names be prohibited.
  Spec, common schema, generated validators and blob tests now reject them;
  no special dot encoding is needed. Other dotted names and dot segments in
  longer domains remain valid. Contract corpus expanded to 217 examples.
- Integration: Workers RPC's recursive conditional types exceed TypeScript's
  instantiation depth for the recursive JSON `Data` type. Domain own/read/renew
  keep the generated `Task` internally but expose a finite internal RPC DTO
  with `data: object`. Wire payloads stay unchanged and are validated against
  generated response schemas in HTTP tests. No type-error suppression or
  `unknown as` casts were used for this boundary.
- Supervisor corrected metadata paging to avoid loading up to 501 task payloads
  that are omitted from the response (potentially over 128 MiB). Queries now
  project only summary fields.
- Supervisor HTTP integration checks passed: full authenticated task/reply flow
  and forbidden-target Consume atomicity. Agent checks report 10 domain SQLite
  tests and 69 ID/blob runtime tests passing; integrated gate pending.
- Simplify: three review-only reuse/quality/efficiency passes found no material
  changes. Exact `/error` own-glob expansion follows spec §4.13; automated
  workers will refuse error topics in phase 5, leaving them to operators.
- Independent Astra high review (`phase2_astra`, fresh `gpt-6-astra`, high):
  independently ran all 159 Workers tests and confirmed two P2 findings.
  First, 4096 entries do not bound cache bytes: a legal 1-million-character
  scope was accepted, and 150 distinct cached identities retained 143.15 MiB.
  Added an 8 MiB conservative retained-byte budget and oversized-entry bypass;
  the same reproduction retains four charged entries within budget while all
  identities still authenticate. Second,
  unconditional error fallback wording conflicted with append-only grants for
  manual Own of error topics. Spec §6.1 now explicitly restricts automated
  workers to non-error topics, narrows the fallback guarantee, and describes
  manual create grants; design §5.4 requires the library restriction too.
  Astra accepted the finite RPC DTO boundary. Focused re-review pending.
  A further targeted probe confirmed that a 4 MiB own glob fits the request
  cap but expands beyond SQLite's 8 MB row limit and returned 500. A 7 MiB
  combined UTF-8 domain/expanded-scope serialization cap is now documented and
  enforced before writes; serialized strings are reused. Real HTTP tests pass
  for the exact 7 MiB boundary, one byte above it, the original expansion case,
  and no partial identity insertion.
- Verification: supervisor `make check` passed all 159 Workers-runtime tests,
  220 Python tests, 217 shared examples against both schema and standalone
  validators, codegen drift/type fixtures, strict TS/mypy, Ruff/ESLint/Prettier,
  and Svelte checks. Live R2 signed-size enforcement remains external.
  After all review fixes, supervisor reran `make check`: 167 Workers tests,
  220 Python tests, 217 examples and all strict/static/drift checks passed.
- Focused Astra high re-review accepted the cache, storage and contract fixes
  (23 auth tests; cache reproducer actual heap about 3.86 MiB). It confirmed
  one additional P2 aggregate boundary: five legal identities with 3.5-million
  character own globs make the former all-at-once Identity List exceed RPC's
  32 MiB limit. Internal bounded pages plus streaming of the unchanged HTTP
  envelope are implemented, with an over-32-MiB regression test. Metadata
  selection and a single bounded payload query share one transaction per
  page; subsequent pages respect backpressure and cancellation. Supervisor
  directly reviewed the small follow-up changes for reuse, quality and
  efficiency. Final supervisor `make check` passed 175 Workers tests, 220
  Python tests, 217 examples and every strict/static/drift check. Focused
  Astra re-review of the streaming fix is pending.
- Final focused Astra high re-review: clean. It independently ran 48 auth and
  router tests and the original reproducer now returns 200 with 35,000,796
  bytes of valid JSON, all five exact identities/scopes, and no token hashes.
  It reviewed paging, bounds, cancellation, backpressure, continuation failure
  and concurrent changes. All four confirmed P2 findings are resolved.

## Phase 3 — client, operator CLI, deployment and packaging

Status: accepted; simplify and independent Astra high gates passed.
Live R2 acceptance subsequently passed; see phase 4 evidence below.

- Scope: typed client/configuration/errors, operator commands, pinned-Wrangler
  deploy/status, bundled Worker and wheel/sdist builds, local conformance.
- Read-only deployment preparation verified pinned CLI output shapes and
  lifecycle replacement behavior. Existing OAuth can read R2 metadata; S3
  signing credentials remain unavailable.
- Supervisor found a prune/Renew race: Renew preserves the ID, so an operator
  Delete by listed ID could remove recently renewed work. Added optional
  atomic `lease_before` to Delete, schema/type generation, valid/invalid
  examples and runtime regression coverage. Prune uses it; standard Delete
  is unchanged. Contract corpus now has 219 examples.
- Deployment checkpoints nonsecret coordinates after upload so expected
  setup stops resume the intended target. Unconfirmed admin candidates remain
  unconfirmed after propagation timeouts; no conclusion about the old token
  is inferred. Pinned deploy targets accept bare hostnames or HTTPS origins.
- Agent verification: 102 client/config tests, 26 CLI tests, 47 deployment
  tests, 4 build/install tests, and 138 local conformance checks (6 monitor
  examples deferred to phase 6). Supervisor integrated verification pending.
- Supervisor integrated verification passed: 176 Workers tests, 401 Python
  tests, 138 conformance checks (6 explicit monitor deferrals), 219 shared
  examples, generated drift/type checks and strict TS/mypy/lint/format/Svelte
  checks. Wheel and sdist built successfully, including wheel-from-sdist.
  Import classification was made explicit so Ruff is consistent across root
  and Python working directories.
- Simplify: reuse pass clean. Efficiency reproduced P2 descendant processes
  surviving a Wrangler timeout; quality reproduced P2 lost credential-update
  state after the early target checkpoint. Added isolated process-tree cleanup
  on timeout/interruption and a durable `r2_credentials_pending` flag cleared
  only after successful secret bulk. Fresh pairs are required while pending.
  Original failures reproduced, then 90 deploy/config regression tests passed
  with strict mypy and Ruff. Supervisor follow-up verification pending.
- First installed-wheel live attempt stopped at read-only whoami preflight
  because output was not JSON; no resources were created. The subsequent
  exact whoami command returned valid JSON. Live bootstrap will be retried
  using the corrected candidate.
- Supervisor follow-up passed 407 Python tests, strict mypy/Ruff, and rebuilt
  wheel/sdist; earlier unchanged service/conformance checks remain applicable.
- Installed-wheel live retry succeeded through bootstrap: created bucket and
  seven-day lifecycle, uploaded Worker, printed and authenticated a new admin
  candidate, then exited 4 for missing R2 keys as designed. Test admin token
  was redacted and not retained; future acceptance will explicitly rotate it.
  No secrets were written to the selected config.
  Worker: `https://service.example.invalid`.
  Bucket/name: `[SERVICE]`.
  Temporary config: `[TEMP]/config.toml`.
  User was asked for bucket-scoped R2 credentials in an ignored local file;
  full upload/download and wrong-size checks remain pending.
- Independent Astra high review (`phase3_astra`, fresh `gpt-6-astra`, high)
  independently passed 181 client/config/CLI/deploy tests, 138 conformance
  checks (6 monitor deferrals), and 11 DomainObject tests. It accepted pending
  credential recovery, POSIX process cleanup and conditional Delete. One P2
  was found: inherited `CLOUDFLARE_ENV` and `WRANGLER_CI_OVERRIDE_NAME` can change
  the Worker target before upload. A real pinned local dry-run reproduced
  both overrides. Both variables are now removed at the subprocess boundary;
  an actual pinned normalization/dry-run regression proves the intended name
  is preserved with networking blocked. All 54 deploy tests, strict mypy and
  Ruff passed. Focused independent Astra re-review is pending.
- Final focused Astra high re-review: clean. Independently reran all 54
  deployment tests, including the real pinned target regression. Explicit
  account selection remains intact; no new material findings. All phase 3
  findings are resolved. Final wheel/sdist rebuild includes this correction.

## Phase 4 — durable requester

Status: accepted after simplify and clean independent Astra focused re-review.

- Scope: cross-platform durable no-replace filesystem operations, request and
  reply stores, request/wait/cancel/inbox/resend/prune and fault/race tests.
- Read-only filesystem preparation retrieved primary POSIX, Apple and Windows
  documentation. `exists` must also be a durability barrier; parent entries
  and Windows/macOS flush differences require explicit treatment.
- Initial verification and review evidence follows below.
- Additional isolated remote verification passed using the reviewed phase 3
  wheel: actual Create/Own/Renew, then redeployment preserving the exact held
  task plus identity token/admin secret, then atomic Consume/reply Own/Delete
  and stale-ID fencing. Temporary identity was revoked and test tasks removed;
  credentials existed only in the test process's memory. This proves redeploy
  preservation; a later different-bundle upgrade remains a final acceptance
  check. Test helper: `[TEMP]/remote_state_check.py`.
- Clarification: request-record `data` is the exact Create task payload after
  request/reply correlation fields are set; domain/topic are separate fields.
  Explicit resend applies to submission-unknown records, preserving immutable
  known task sidecars. Cancel `not_found` means taken or removed; it does not
  prove which happened, and waiting metadata is retained.
- Live R2 acceptance passed using the supplied ignored credential file:
  installed-wheel deploy returned exit 0 and `verified: true`; task/blob probe
  and cleanup passed; a 17-byte upload against a signed 16-byte Content-Length
  was rejected with 403 and created no object; correct-size upload/download
  and SHA-256 matched. No R2/admin values appeared in logs or config. File
  permissions were restricted to 0600. Blob samples expire under the seven-day
  lifecycle. Test helper: `[TEMP]/live_r2_check.py`.
- Supervisor added real bundled-Worker conformance: lost committed Create
  response recovers after Store restart, duplicate replies retain the first,
  local replies work offline, and lost committed Delete preserves the durable
  reply. Both integration tests passed.
- Supervisor found escaped isolated surrogate strings could wedge publication
  or UTF-8 stdout. Local JSON and CLI output now preserve them with JSON
  escapes; unencodable correlation IDs are stored unmatched. Added targeted
  serializer and raw-response tests; service protocol is unchanged.
- Integrated supervisor `make check` passed: 514 Python tests, 176 Workers
  tests, 140 conformance checks (6 monitor deferrals), 219 examples and all
  strict/static/drift checks. Linux/Darwin/Windows static typing passed in
  focused agent checks. Runtime process races, paused-winner durability,
  cleanup/crash points, store corruption and deadline cap tests passed on Linux.
  Native OS evidence follows below.
- Simplify: reuse and efficiency clean. Quality reproduced one P2: Python's
  permissive JSON parser accepted saved NaN/Infinity and overflowing floats,
  allowing a corrupt existing reply to acknowledge a valid duplicate. Strict
  float/constant hooks now reject nonfinite values before acknowledgement.
  Added parser cases and five Store regressions; 141 focused tests and strict
  Linux/Darwin/Windows typing passed. Supervisor `make check-python` then
  passed all 535 tests, Ruff and strict mypy.
- Native macOS: 257 current filesystem/store/config/client/requester/operator
  CLI/JSON/package tests passed on the supplied Mac in an isolated checkout
  at `[TEMP]/repo`. Publication also passed under
  the actual default `~/Library/Application Support/tasklease` directory.
  The original checkout was left untouched. Safe-chain's minimum package age
  blocked new codegen dependencies, so native runtime checks used an
  age-qualified runtime/test environment; no guard was bypassed. Locked
  codegen/build checks run on Linux. Native Windows remains pending the
  final-candidate agent prompt requested by the user.
- Independent Astra high review: found one P2 in generated-ID recovery:
  after successful Create, failure or interruption during `--wait` omitted
  the request ID. Submission and wait now share the recovery boundary;
  errors print the saved state and wait command, and unknown submissions
  retain their explicit resend guidance. Seven regressions cover ordinary
  and resent submissions, transport/protocol failures and Ctrl-C. All 29
  requester CLI tests and strict mypy/Ruff passed; all 29 also passed natively
  on macOS. Focused independent Astra high re-review is clean, and independently
  ran 229 focused tests plus the final 29 CLI tests. No unresolved material
  findings remain.
- Review scope clarification: cancellation's intent-first removal protects
  ordinary process-crash ordering. Local removals do not promise persistence
  across power loss. A resurrected record never automatically reposts;
  resend always requires an explicit user action. The documented publication
  durability guarantee is unchanged.

## Phase 5 — worker runtime

Status: accepted after simplify and clean independent Astra high review.

- Scope: capacity-before-Own library, deadline/renewal and fenced completion,
  bounded error routing, generic echo/plugin CLI and graceful stop controls.
- Portable stop files use the existing identifier hash rather than the raw
  label, preserving case distinctions and avoiding Windows reserved names and
  filename limits. The design records the offline stop command and hash.
- Clarified that a stable task ID requires no ID mutex, while deadline/lost
  state is synchronized and an independent watchdog fences blocked or late
  renewal responses.
- Supervisor review found a short-lease retry issue: after a failed Renew,
  sleeping the entire remaining subsecond lease left no time to retry. Retry
  delay now respects the renewal interval and a fraction of remaining time.
  Error-text normalization also prevents surrogate characters in handler
  exceptions from poisoning the bounded fallback.
- Four real packaged-Worker conformance checks passed: committed-but-lost
  Consume response yields exactly one reply; forbidden reply target routes to
  the automatic error grant; escaped-surrogate wire data drains using bounded
  ASCII JSON text; and a lost Renew response recovers while a one-second lease
  is renewed during active work.
- Native macOS core verification passed all 125 worker/client tests, including
  watchdog timing, renewal faults, bounded fallback and thread cleanup.
- An active-handler stop test reproduced a publication/removal race: the
  watcher could unlink a marker before durable publication's final flush.
  Stop markers now have an explicit transient, empty exclusive-create
  contract; they contain no task data and require no post-publication path
  access. The watcher retries Windows sharing violations. Immutable requester
  publication keeps its durability contract.
- Simplify: reuse, quality and efficiency passes clean. Quality independently
  ran 170 worker/client/CLI/control tests; efficiency ran 125 worker/client
  tests. Supervisor reviewed the final transient marker correction for reuse
  and efficiency; quality independently reviewed it too.
- Integrated verification passed: 647 Python tests; 176 Workers tests;
  144 conformance checks, with only the six phase-6 monitor deferrals;
  219 contract examples; generated drift, strict TS/mypy, lint/format and
  Svelte checks. A test module was renamed to avoid duplicate mypy module
  names before completing the Python/conformance gates.
- Native macOS passed 589 runtime tests, excluding only the Node/build and
  pinned-Wrangler deployment suites already verified on Linux. This includes
  actual first/second signal behavior, active-handler stop files, filesystem
  races, requester recovery and renewal/fencing. Native Windows remains
  pending the final-candidate agent run.
- Independent Astra high review: clean. Fresh `gpt-6-astra` at high effort
  independently passed 170 worker/client/CLI/control tests and reviewed the
  complete phase against spec/design, including timing and error boundaries.
  No material findings. Uncooperative custom transports can delay renewal
  thread join; the watchdog still marks loss and threads cannot accumulate.

## Phase 6 — monitor and operations

Status: accepted after simplify, independent Astra review and native verification.

- Scope: scoped consistent snapshots, read-only local server and local-store
  views, Svelte dashboard, packaged assets and platform startup/stop templates.
- Preparation found aggregate snapshots can exceed RPC's 32 MiB value limit,
  and SQL cursors across awaits have no snapshot isolation. Snapshot capture
  now spools bounded chunks inside one transaction for a byte-stream Response,
  with two-stream admission, expiry and cleanup. Wire schema is unchanged.
- Clarified hour windows as current bucket plus the previous `hours - 1`,
  retaining authorized historical statistics independently of live queues.
- Startup templates are canonical package resources with an offline CLI
  export command and instructions in `deploy/`. Native `plutil` parsed the
  launchd template; `systemd-analyze verify` accepted the user unit (unrelated
  host-unit warnings remain). XML/plist parsing passed. Checked current
  primary platform references and the Mac's installed launchd manual;
  bounded launchd unload timeout avoids an infinite shutdown wait, and
  systemd mixed kill mode preserves handler subprocesses during graceful stop.
- Microsoft's published Task Scheduler XSD independently validated the Windows
  XML. Wheel checks now verify all four templates and exercise offline export
  from a clean installation with Node absent.
- Service agent passed 188 Workers tests, including a 36,080,125-byte actual
  RPC snapshot with 110,000 statistics rows, parsed incrementally. Schema 3
  adds only temporary snapshot tables; migration preserves task state.
- Dashboard strict Svelte/build checks passed. Added pinned
  `prettier-plugin-svelte` so the existing formatting gate covers Svelte files.
  Hourly charts retain each domain's capture time across hour boundaries.
- Integrated supervisor gate passed 714 Python tests, 188 Workers tests,
  all 150 conformance checks with no deferrals, 219 examples and every
  strict/static/drift check. Wheel and sdist built successfully. Native macOS
  passed 656 runtime tests, excluding Node-dependent build/deploy suites.
- Browser verification used an actual local server with fake service/store
  data: populated overview, expanded queue metadata, escaped script text in
  reply JSON, hourly charts/table, HTTP-502 stale warning and recovery all
  worked. No real credentials were used in the browser fixture.
- Simplify: reuse and quality clean. Efficiency reproduced a P2 where 100
  answered 250 KB requests produced a 25,050,938-byte monitor snapshot with
  no pending requests. The server now filters answered records before
  serialization; pending and unknown requests plus inbox replies remain.
  The large-input regression, readonly checks and all 135 focused tests pass;
  independent efficiency reran 63 monitor/CLI tests and quality reran 135.
- Independent Astra high review: clean after the missing-dashboard correction.
  Absent root/index assets now serve static HTML with HTTP 503 and actionable
  build/reinstall guidance. Host/path guards remain; two real-socket tests
  independently passed. Astra also independently passed Svelte checks and
  all 13 committed fixture-based chart/model Vitest tests. `make check`
  includes that suite, as required by design §7.4.
- A final Mac rerun exposed intermittent connection resets during eight
  concurrent refreshes. Controlled native comparison isolated the default
  listen backlog: five allowed only 5/8 successful connections in each of
  three rounds; 32 allowed 8/8 with one refresh. The server now uses a bounded
  backlog of 32. A deterministic regression queues eight complete requests
  before accept starts and fails with the old setting. Five repeated native
  concurrency pairs and all 138 focused Mac tests passed. Independent Astra
  focused re-review and its two Linux concurrency tests are clean.
- Final follow-up passed all 718 Python tests, strict mypy/Ruff and rebuilt
  wheel/sdist. The complete gate also passed 188 Workers tests, 13 monitor
  component/model tests, 150 conformance checks, 219 examples and generated
  drift/static checks. Runtime npm audit
  reports no advisories; existing low/moderate advisories are confined to
  development lint/build tooling and were not resolved by unsafe downgrades.

## Phase 7 — complete-system acceptance

Status: accepted locally after simplify and independent Astra whole-system
review; native Windows and public publication remain external checks.

- Scope: local release/native acceptance tooling, Windows agent handoff,
  clean package installation, live different-bundle upgrade and cross-machine
  request/reply flow, documentation and whole-system review.
- GitHub Actions remains excluded by design §7.4. Package publication is a
  separate explicit release action; no public upload has been performed.
- Actual different-bundle forward upgrade passed: installed phase-3 Worker
  bundle `855f7b17c197…` to completed bundle `6bef2328d14f…`. A held/renewed
  legacy task survived byte-for-byte, with identity/admin credentials and
  statistics intact. The old snapshot route was absent; the new route read
  the preserved task after schema migration. Post-upgrade Consume/reply and
  stale-ID fencing passed, as did deployment's actual R2 probe. All temporary
  test tasks were removed and the identity revoked. Helper:
  `[TEMP]/final_upgrade_check.py`.
- Cross-machine acceptance passed using clean installed wheels: Linux Store
  submitted, a macOS generic EchoHandler owned/consumed, and Linux durably
  saved/acknowledged the reply. A restarted Store read it offline; scoped
  snapshot/poller/statistics checks passed. Narrow temporary requester/worker
  identities were revoked and test tasks removed; SSH carried credentials
  through stdin only, with no values persisted or printed. Helpers:
  `[TEMP]/cross_machine_check.py` and
  `cross_worker.py` in that directory.
- `make release` now runs checks/build and publishes only the current
  version's wheel/sdist when explicitly invoked. Only `make -n release` was
  used to verify the recipe; no package publication was executed.
- Added stdlib-only acceptance export, shared manifest/path integrity checks,
  an installed-wheel/no-Node native runner with JSON/JUnit/full logs, and
  Windows handoff/release instructions. Normal Python gates include the new
  tooling tests and lint/type-check all Python scripts.
- Simplify reuse and efficiency independently reproduced one P2: timeout
  cleanup could leave a SIGTERM-resistant descendant alive after its parent
  exited, and Windows taskkill failures skipped fallback termination. The
  standalone runner now follows the established Wrangler cleanup strategy:
  final POSIX group kill, Windows failure fallback and parent reaping. The
  resistant-child and three Windows failure regressions pass; all 27 tooling
  tests passed independently before the additional review fixes below.
- Final review found three further P2 gaps and authors fixed each: the
  documented monitor `--domain` flag now selects only a permitted service
  domain while preserving the all-domain default and local views; the uv
  version probe now uses the controlled process-tree runner; and native
  acceptance binds extracted bytes to the exact verified ZIP before any
  command runs. The original stale-extraction/new-ZIP false pass is covered
  by a failing-before/fixed-after regression. New archive member-integrity
  and resistant-wrapper regressions pass. Focused checks passed 153 monitor/
  CLI/store tests, 33 tooling tests and strict checks across all 52 files.
- Final independent Astra high whole-system review and focused re-review are
  clean. It independently ran 383 tests across critical production/tooling
  paths, then 186 focused acceptance/monitor/store tests, reproduced the
  original ZIP mismatch and verified rejection before command execution.
  Simplify quality independently reran all 33 tooling tests and accepted the
  controlled version probe and ZIP/extracted-file linkage. No material review
  findings remain; actual candidate native execution follows below.
- Initial phase-7 integrated gate passed 745 Python/tooling tests, 188 Workers
  tests, 13 dashboard tests, 150 conformance checks, 219 examples and all
  static/drift/build checks. Final correction verification, focused reviews
  and native bundle execution are recorded below.
- Final follow-up passed all 766 Python/tooling tests, strict checks across
  52 Python files and rebuilt wheel/sdist. Unchanged service/frontend gates
  passed 188 Workers tests, 13 dashboard tests, 150 conformance checks and
  219 shared examples with generated drift checks. All review findings are
  resolved; no package was published.
- Actual exported-candidate acceptance passed from clean installed wheels on
  both Linux and macOS: 675 runtime tests each, zero failed/skipped, plus the
  isolated no-Node/PATH-empty probe of package bytes, dashboard, Worker and
  all four startup exports. Both reports match archive, source-tree and wheel
  hashes. Preflight ZIP SHA-256:
  `fcdeb1e38105eb1ad36d8453abced5bf598a290fd9f9c8d0a8bb2c530aef82ac`.
  It was explicitly exported from the staged review candidate with dirty
  status recorded. Reports are at
  `[TEMP]/native-linux.json` and
  `native-macos.json` in that directory. The clean final Windows ZIP will
  differ only in acceptance-document evidence and commit metadata; package,
  tooling and runtime-test bytes are checked for identity before handoff.
- Windows handoff: [agent prompt](windows-agent-prompt.md), a source/wheel
  ZIP and its trusted SHA-256. It requires OS/tool versions, exact artifact
  identities, native test counts/skips/failures and full tracebacks, plus
  native Task Scheduler XML parsing without registering a task. Until that
  report arrives, Windows runtime behavior remains unverified.

## Native Windows acceptance correction — 2026-11-07

Status: accepted after corrections, independent reviews and native qualification.

- The Windows agent tested clean detached `e63dd871f40e49c5b62ef607c26e8e2743430715`:
  665 passed, four failed, six expected platform skips. Installed-wheel probe
  passed with Node absent. Original source and evidence were preserved.
- Windows 11 Pro x64 build 26300.9711; Python 3.12.14, uv 0.13.6,
  pytest 9.2.0, jsonschema 4.26.0, Node 24.22.1 and npm 11.21.1.
- Original acceptance ZIP SHA-256:
  `327b723b6b730161a883ca2f208af76f9161be0057c28d5d5bfd309965c65fb5`;
  source tree `1c33634ad33815e7479734457624becd786a8c64160c57b198881532f1ac60ff`;
  wheel `4d3bbe0a00e82c71a61ec7f4738543038ae220797be8761738dee780f2eda200`.
- Mounted evidence was read from
  `[TEMP]/`.
  Three concurrency failures share errno 13 at the CRT `r+b` publication-flush
  reopen. The fourth is a CP1252-written fixture contradicting the CLI's UTF-8
  input contract. Task Scheduler's real COM parser rejected the UTF-8 XML
  declaration in a Unicode BSTR with HRESULT `0x8004131A`.
- A native COM A/B test reproduced the original encoding failure and accepted
  the same XML without its encoding attribute. No task was registered or run.
- Security qualification also failed: nine development dependency advisories
  and eight installed locked packages newer than the seven-day cutoff, despite
  npm age settings. Independent lockfile age verification and qualified pins
  are being prepared; npm settings alone are not treated as proof.
- Native Windows interop is available through WSL with sandbox escalation, so
  corrected-candidate tests can be run directly in a fresh Windows directory.
- Corrected publication flushes and JSON reads use pointer-width-safe Win32
  handles with read/write/delete sharing, preserving real flush errors and
  closing handles on every path. A deterministic native DELETE-sharing test
  covers Unicode data larger than the read buffer. Five repeated native
  concurrency rounds passed all 20 critical cases; filesystem/store checks
  passed 111 tests with three expected skips.
- Explicit UTF-8 fixtures preserve the CLI contract; a CP1252 negative case
  verifies rejection before publication. Encoding-neutral XML passed both
  native COM Unicode-string and UTF-8-file parsing, including an accented
  working directory. No Task Scheduler task was registered or started.
- Corrected editable-source native Windows runtime: 678 passed, zero failed,
  six expected POSIX-only skips. Evidence:
  `[TEMP]/`.
  This is preliminary runtime evidence; clean installed-wheel qualification
  follows separately.
- Replaced young pins and the vulnerable minimatch graph; added a narrowly
  reviewed deepmerge backport because the primary advisory has no patched
  upstream release. Original tarball integrity, exact patch, license and
  runtime source hashes are recorded under
  `scripts/dependency-policy-vendor/deepmerge/`. Regression tests exercise
  prototype poisoning and merge/API compatibility. No advisory was suppressed.
- Added a built-ins-only gate before npm installation and before source asset
  builds load third-party code. It verifies all 302 locked registry versions,
  including optional packages for other OS/CPU combinations, against the
  seven-day cutoff and exact registry tarball/integrity. Installed mode checks
  hidden-lock parity and actual package versions/links. Lifecycle scripts are
  disabled; esbuild/workerd binaries and all build/test tools work without
  them. npm audit reports zero vulnerabilities, including dev dependencies.
  The supported Worker compatibility date is now `2026-10-30`, with regenerated
  runtime bindings and no use of newer APIs.
- Independent simplify reuse, quality and efficiency passes are clean. The
  reuse pass caught an eager TypeScript import before the asset-build guard;
  the import now happens after validation. Efficiency independently confirmed
  one registry request per package name (290 requests for 302 versions), at
  most eight concurrent requests, and no outstanding requests on success.
- Fresh independent `gpt-6-astra` high review found a stale Wrangler login pin
  in first-use help. It now matches qualified Wrangler `4.156.0`; the existing
  installed-sdist/no-Node probe asserts that help and the generated bundle
  manifest agree. Focused Astra re-review is clean. It independently passed
  71 Python cases (three native-only skips), all 13 policy/backport cases,
  isolated CLI help and the vendor patch's exact upstream-hash reconstruction.
- Integrated local gate passed 772 Python/tooling tests with three expected
  native-only skips, 188 Workers tests, 13 dashboard tests, 150 conformance
  cases, 219 examples, 13 policy cases, strict/static/drift checks and wheel/
  sdist builds. Focused packaging/help revalidation and final native Windows
  clean-wheel/security execution follow below.
- The checkout policy does not lock transitive resolution performed by an
  operator's `npx` during deployment. That existing design boundary is now
  explicit in the release instructions.
- Focused review-fix verification passed all 30 packaging/help tests, Ruff and
  formatting, then rebuilt wheel/sdist. The vendored patch was recorded with
  zero context so Git's whitespace checker preserves the original code's tabs
  without treating unified-diff context markers as source indentation.
- Corrected reviewed candidate passed from fresh installed wheels on all three
  operating systems: Windows 678 passed/six expected skips; Linux and macOS
  each 681 passed/three Windows-only skips. All have zero failures/errors and
  passed the isolated package-byte/dashboard/Worker/template probe with Node
  absent from PATH. Both actual Windows Task Scheduler COM cases passed; no
  task was registered or started. Every report binds identical ZIP, source
  tree and wheel hashes:
  - ZIP `ec1a6c893278871496b09ad70df2adf55da8729c71761790a2d8e48bcd67540d`;
  - source `797b2a1a1cd082d1e32f6d02b28a2ca0654b144f3a05ed3463447e7a1282734d`;
  - wheel `b785007279ccfe0f63d2d01659ddec6107187d230ac5efa15320c4756185b949`.
  This preflight was explicitly exported from staged reviewed changes atop
  `e63dd87`, with dirty status recorded. Subsequent edits update acceptance
  documentation only; package, tests, build tools and dependency bytes match
  the qualified candidate.
- Windows evidence, including exact commands, JUnit, all skip reasons, probe
  and full pytest logs, is preserved at
  `[TEMP]/`.
  Windows qualification separately copied source so Node builds could not
  alter the verified runtime bundle: pre-install and installed-tree age/source
  gates passed at the stricter `2026-11-01T00:00:00Z` cutoff; fresh `npm ci`
  kept lifecycle scripts disabled; audit reports zero at every severity;
  policy/backport tests passed 13/13; Workers tests passed 188/188; complete
  Vite and bundled-Worker asset builds passed with native Windows binaries.
- Linux report: `[TEMP]/native-report.json`.
  macOS report: `[TEMP]/native-report.json` on
  `[HOST]`, copied to
  `[TEMP]`. Native Python versions
  were 3.12.14 on Windows and 3.12.12 on Linux/macOS. All original checkouts
  and initial failed-candidate evidence were left untouched.
- Phase 7 is closed. All seven implementation phases and their review gates
  are accepted; public package publication remains unperformed.

## Post-acceptance simplification: glob length cap

- Topic globs are capped at 256 characters in the schema and spec §3. Identity
  Add rejects an own glob whose `/error` grant would exceed the cap. This
  replaces the 7 MiB aggregate identity check, and Identity List pages are now
  64 records with no byte budget: a maximal legal identity serializes to about
  265 KB, so a page is about 17 MB.
- The token cache keeps its byte budget: 4096 maximal identities would still
  exceed an isolate's memory. Its oversized-entry guard stays only to keep
  eviction finite. Identity List keeps streaming, since the identity count is
  unbounded.
- Tests: new valid/invalid schema examples at the 256/257 boundary; Workers
  tests cover the expanded-grant boundary (250 accepted, 251 rejected, nothing
  written) and stream 130 maximal legal identities (over 32 MiB) through
  several internal pages.

## PyPI trusted publisher setup — 2026-11-08

- Implemented in isolated `codex/pypi-trusted-publisher` worktree based on
  merged `811528d`, while the separate dashboard feature remains in its own
  checkout. Scope is the publishing workflow and release/design documentation.
- Matches the supplied pending publisher exactly: project `tasklease`, GitHub
  repository `provos/tasklease`, workflow filename `workflow.yml`, no required
  environment name. The file is `.github/workflows/workflow.yml`.
- Workflow dispatch is manual and limited to this repository's `main` branch.
  It accepts an existing stable version tag reachable from `main`, verifies
  the tagged package name/version, and checks/builds that exact commit. No
  routine push/PR/release-event jobs were introduced. Default `publish=false`
  saves artifacts only. An explicit `publish=true` permits the separate upload
  job after all build/check steps succeed.
- Reuses `make install`, `make check`, and `make build`; the build job has only
  read access. The publishing job has `id-token: write`, downloads that run's
  exact distributions, and uses the official PyPA action for OIDC, metadata
  verification and attestations. It has no repository checkout or build code.
  No PyPI token/secret or GitHub environment configuration is required for
  the provided registration. Official action versions are pinned to verified
  release commit SHAs; Node, Python and uv versions are explicit.
- Local actionlint 1.7.12 passed after its official binary checksum was
  verified. Workflow Prettier check and Git whitespace check passed. Ten
  disposable-Git tests exercised the workflow's exact validation script:
  annotated tag acceptance, missing/mismatched/invalid tags, package-name
  mismatch, main ancestry, and shell-injection rejection.
- Fresh install passed all 302 locked registry age/source checks and reported
  zero npm advisories. Release checks passed 799 Python/tooling tests with
  three expected native-only skips, 187 Workers tests, 13 dashboard tests,
  223 examples, all 13 dependency-policy tests and strict/static/drift checks.
- Initial full conformance reported one timing-sensitive failure in the
  existing one-second lost-renew-response case (no reply within its wait).
  The unchanged focused case then passed, and the full conformance rerun
  passed all 154 cases. No runtime/test behavior was changed for this setup.
  Final wheel/sdist builds passed. Logs are under
  `[TEMP]`.
- Independent fresh Astra high review, including simplify reuse/quality/
  efficiency, found no material issues. It checked the PyPA action source,
  permissions, ref/tag guards, artifact isolation, registration matching and
  release instructions. No GitHub workflow was dispatched, no OIDC exchange
  or PyPI upload was attempted, and no service was deployed. Authentication
  and first publication remain unverified until an authorized publish run.

## 0.1.0 release candidate — 2026-11-08

- Prepared from `4aa5c40`, retaining the initial `0.1.0` package version.
  Added the user-selected Apache-2.0 license to the repository, Python
  metadata/distributions and all first-party npm workspace manifests. Added
  a packaged long description and repository/changelog URLs. The changelog
  records the initial release candidate; PyPI publication remains pending.
- Asset builds now include full upstream license texts for Ajv's embedded
  validator runtime, aws4fetch, Vite's runtime helper and the dashboard's
  actual bundled dependencies (Svelte and clsx). Vite generates the dashboard
  report; the service bundle includes the combined `THIRD_PARTY_NOTICES.md`.
  Packaging tests verify upstream license bytes, Apache metadata and license
  inclusion, no-Node sdist rebuilding/installation, and rejection of either
  missing notice file. The first-release metadata checklist item is complete.
- `make install`, `make check` and `make build` passed. The final check run
  includes all 302 locked dependency age/source checks, zero npm advisories,
  all 13 dependency-policy tests, 223 contract examples, generated-code drift,
  formatting/linting, strict TypeScript/Svelte/Python checks, 191 Workers
  tests, 32 dashboard tests, 801 Python/tooling tests with three expected
  native-only skips, and all 154 local Worker conformance tests.
- Clean candidate export at `0a562deade46095a897b75ff9c5c7febeee83435` passed
  identical installed-wheel/no-Node acceptance on Linux, macOS and Windows.
  Linux and macOS each passed 708 runtime tests with three native-Windows
  skips; Windows passed 705 with six expected POSIX/platform skips. All had
  zero failures/errors, the same source/wheel/archive hashes, and successful
  packaged-resource probes. Windows passed both native Task Scheduler COM
  test cases and a separate exported-template parse without registering a
  task. Python was 3.12.12 on Linux/macOS and 3.12.11 on Windows.
- Candidate identities:
  - acceptance ZIP: `fbbaed45d184dd8ccf8096c9ee4d564ecb1f1cb63c78cb58999d55f3ed79a5fb`;
  - source tree: `efe8bd51d82da266760442a0cdf7f458ae183f1a22e261d31d5e783413b7cbe4`;
  - wheel: `d45fc55ebbbc8a2e2b2d24c38424ebf83a9cf1a7d16a7df2e954a4abbdb781ae`;
  - sdist: `358c560c5f1639c67bd0f503f8d836d0f7c271d973f8f96dadb3cdb4ee3a9ff7`.
- A fresh `[SERVICE]` Worker in the acceptance account
  reused only the dedicated `[SERVICE]` test bucket. An
  installed earlier phase-3 wheel bootstrapped it; the installed candidate
  upgraded it. The different-bundle upgrade preserved the exact held task,
  identity/admin credentials and statistics, then passed snapshot migration,
  atomic reply and stale-ID fencing. Both deployments passed real task/R2
  probes. Wrong signed Content-Length returned 403 without creating an
  object; the correct upload/download and SHA-256 passed. The temporary
  identity was revoked and the new Worker was deleted after acceptance. The
  earlier acceptance Worker/bucket were not redeployed or deleted; probe
  objects use the existing seven-day lifecycle. No credentials were logged
  or saved in the candidate or service configuration.
- Full local logs, native JSON/JUnit/probe/pytest reports, the verified ZIP,
  redacted live deployment results and cleanup evidence are preserved under
  `[TEMP]/`. This evidence-only documentation update
  does not change the qualified package, build inputs or tests.

### Main README revision

- Per user direction, removed the separately maintained `python/README.md`.
  The custom metadata hook now reads the repository's main `README.md`; the
  sdist build includes that exact snapshot as `README.md`, and metadata uses
  the packaged snapshot when building outside the checkout. Tests verify
  exact description bytes and successful no-Node sdist rebuilding/install.
- Repeated the complete `make check` and `make build` successfully, with the
  same final counts above. Repeated native acceptance on the rebuilt wheel:
  Linux/macOS each passed 708 tests/three expected skips and Windows passed
  705/six expected skips, including native Task Scheduler parsing. All three
  verified the same clean source snapshot at
  `cbb5299a899daec7707742ec812cf69a4fdfb614` and the same candidate hashes.
- These final distribution identities supersede the earlier candidate:
  - acceptance ZIP: `392bb7fc5c298f7a8a9a2262b2eb520a0c7e52ed803aad8a763e0915bde8a3de`;
  - source tree: `f2916b0f2b7de0054477b1eab97eb162b8d17230565ae52b87e420746c6d3bf2`;
  - wheel: `3d3b4acdf0800810bd0844ab92afb0fc34bd0892bc4090a01a60c4b9b7d8d03b`;
  - sdist: `be9d222522e0233616489968ef11d41e0d567b3061efa6d55764d7ba4ed2c309`.
- Python and executable dashboard/Worker bytes match the live-qualified
  candidate exactly. Besides distribution metadata, only Wrangler's generated
  build-timestamp README and debug source map differ. The live Cloudflare/R2
  results therefore cover the same Worker JavaScript. Final reports, full
  check/build logs and byte-comparison evidence are under
  `[TEMP]/readme/`. PyPI still returned 404 for
  `tasklease/0.1.0` during preparation; the GitHub release remains a draft.

## First PyPI publication (2026-11-08)

- Published `tasklease 0.1.0` from the final `v0.1.0` tag at
  `c373fbf94da11d0f4ab3fdad20978100b4dfca99`, including the pipeline-worker
  change. The tag's annotated object is
  `c75b7ac4ec6189288310488da5c5e2d35024bc74` and remains unchanged after
  publication. The [trusted-publisher run](https://github.com/provos/tasklease/actions/runs/42573194865)
  completed both build and publishing jobs successfully, including metadata
  checks and attestations. It reran the full checks: 191 Workers, 32 dashboard,
  809 Python/tooling tests with three expected skips, 154 conformance tests,
  and the dependency, audit, generation, formatting, lint and type gates.
- Verified both files' SHA-256 hashes against PyPI's release JSON metadata
  and the publishing run's artifacts:
  - wheel: `3e62b9aa3a718d05ad1ff1e5f7e2f39b4ed57322422de22ec99d65fc7a80d9d7`;
  - sdist: `71f237ef37e4cdb1b978048866c32617d8f83b6b57b5e56198eb2fcaabc60015`.
  The main README description/sdist snapshot, Apache-2.0 metadata/license,
  full bundled third-party notices and exact tagged worker source passed
  artifact inspection. These published files supersede the earlier draft
  candidate distributions and hashes above.
- Installed `tasklease==0.1.0` from `https://pypi.org/simple` into fresh
  environments outside the checkout on all three platforms, without cached
  package resolution. `tl --version` returned `tl 0.1.0`; help and isolated
  installed-wheel/no-Node resource probes passed. Native runtime tests passed:
  Linux 716/three expected skips, macOS 716/three expected skips, and Windows
  713/six expected skips. Windows Task Scheduler parsing passed without
  registering a task. Every report binds the same published wheel and clean
  tagged source snapshot.
- macOS Safe-chain initially suppressed the newly published version under
  its minimum-age policy. The user approved a one-time exception solely for
  SHA-256-pinned `tasklease==0.1.0`, installed with `--no-deps`. Runtime and
  test dependencies were installed separately under their existing age
  checks; no persistent security setting was changed.
- A fresh `[SERVICE]` test Worker, using only the existing
  dedicated acceptance bucket, bootstrapped from the earlier installed bundle
  and upgraded from the fresh PyPI installation. The exact held task,
  identity/admin credentials and statistics survived. Snapshot migration,
  atomic reply/fencing and real R2 signed-size rejection/upload/download
  checks passed. The temporary identity was revoked and the new Worker was
  deleted; the existing acceptance Worker/bucket were not redeployed or
  deleted. Logs redact credentials, and none were persisted in configuration.
- PyPI: [tasklease 0.1.0](https://pypi.org/project/tasklease/0.1.0/).
  GitHub: [v0.1.0 release](https://github.com/provos/tasklease/releases/tag/v0.1.0).
  The release's wheel/sdist match PyPI exactly, and its checks archive retains
  publishing logs, PyPI metadata/hash verification, native reports and
  redacted deployment/cleanup evidence. Local evidence is preserved under
  `[TEMP]/`.
- Updated the main README's PyPI installation instructions, marked the
  first-release setup/publication acceptance complete, and finalized the
  changelog. This documentation follow-up does not modify the published tag
  or distributions.

## 0.2.0 candidate: offline service and blob helpers (2026-11-09)

- Prepared an uncommitted candidate based on
  `f2c22dc174957adf90ab26a9124ece2eed2e6569`. Added typed `FakeBoard`, streaming
  blob transfer helpers and public request-ID/scope predicates, with usage
  documentation and shared fake/Worker conformance. Optional runtime behavior
  changes from the handoff remain separate; corrected the documented
  `WorkerLoop` domain argument. No service upgrade is required for these APIs.
- Three implementation agents owned disjoint files. Three review-only
  simplify passes found no worthwhile reuse, quality or efficiency changes.
  Two independent `gpt-6-astra` high-effort reviews each reproduced nested-JSON
  drift against the actual Worker. Fixed validation and serialization with
  iterative traversal, removed redundant recursive data copying, and made
  snapshots stack-safe. Shared 500-level array/object lifecycle regressions
  now pass on both targets. Both reviewers rechecked the fix independently
  and reported no remaining material findings.
- Integration also checked JavaScript number formatting at data-size limits,
  upload mutation detection, raw-byte download verification, and blob-date
  boundary behavior. A seeded differential probe of 99,946 finite IEEE754
  values found no number-rendering mismatches with `JSON.stringify`.
- `make install`, `make check` and `make build` passed on macOS with Node
  `26.7.0`, Python `3.12.12` and uv `0.9.15`. The full check included 191
  Worker tests, 32 dashboard tests, 916 Python/tooling tests with three native
  Windows skips, and 386 conformance tests with 36 explicit capability skips.
  Conformance skips are 35 unsupported fake admin/operator/declaration/monitor
  cases and one local-Worker signed-transfer case. Dependency policy checked
  302 locked registry versions, the installed tree matched, and audit found
  zero vulnerabilities. Formatting, generation, schema, lint and strict type
  checks passed.
- Installed-wheel acceptance rebuilt the sdist without Node, installed away
  from the checkout, blocked socket connections and completed real-client task
  and blob-helper round trips. Two existing tests now use the injected package
  version rather than `0.1.0`; temporary test environments use POSIX symlinks
  so uv's macOS shared-library interpreter remains usable.
- Inspected both distributions: the new modules and `py.typed` are present,
  public module bytes match the working source, the bundled service reports
  `0.2.0`, and runtime dependencies are unchanged. The private handoff remains
  untracked and is absent from both artifacts. Artifact identities:
  - wheel: `f29e5e1eca7a38f4109953ac893895f7c7fb8f5aa25290760a12fc6c01bfcb85`;
  - sdist: `1fbe86a63778e4c941390157de8aa8864a7c720032238921c66168ea13d37119`.
- Local logs and artifact inspection are preserved at
  `[TEMP]`, `[TEMP]` and
  `[TEMP]`. This is a candidate, not a published
  release: native Linux/Windows acceptance, deployed R2 transfer/upgrade
  acceptance and the remaining clean-commit/tag/publishing steps from the
  release guide are outstanding. No FluxShot repository, deployment, release
  tag or published package was changed.

### PR #8 review fixes

- Follow-up to `b4ad4a2`: encoded, preconsumed blob responses are rejected
  before a partial file is created because HTTPX has discarded the original
  stored bytes. Encoded raw streams and unencoded preloaded responses retain
  support. Signing refusals preserve their typed API error as the explicit
  cause of `BlobTransferError`; HTTP transfer diagnostics remain sanitized.
- Shared `is_task_id` and `is_topic_glob` predicates now serve the store and
  fake. Reply correlation uses `is_request_id` directly. The fake derives
  request member sets from resolved generated annotations, including optional
  fields under Python 3.12, while preserving scalar validation and error
  precedence. Topics List groups tasks once and receives the caller's scopes;
  ordinary number formatting avoids unnecessary Decimal conversion.
- Conformance uses a session admin pool and revokes each target's identities
  during teardown, including after failed tests. Cleanup tolerates explicit
  revocation and continues across individual failures. Regression coverage
  checks resource lifetime, encoded-response handling, typed signing causes,
  shared predicates, optional fields, topic aggregation and numeric boundaries.
- Three simplify passes and two fresh, independent Astra high-effort reviews
  completed. The runtime review identified ambient proxy routing in the new
  pooled admin client. An explicit direct transport and a socket-free proxy
  routing regression fixed it; both Astra reviewers rechecked the correction
  and reported no remaining material findings. Two-pass upload integrity
  checks and stack-safe snapshots are retained. Full Python validator
  generation and a broader transfer framework remain outside these fixes.
- Final `make check` passed on macOS: 191 Worker tests, 32 dashboard tests,
  961 Python/tooling tests with three native Windows skips, and 393
  conformance tests with the same 36 explicit capability skips. Dependency
  policy, audit, generation, formatting, lint and strict type checks passed.
  `make build` passed; inspected wheel/sdist module and test bytes match the
  source, runtime dependencies are unchanged, and the handoff is absent.
- Updated `0.2.0` artifact identities supersede the earlier candidate hashes:
  - wheel: `d030eaf3119161eed3b5b25968f0bd9c6407f5fb7f82e39525027995fa9f7c06`;
  - sdist: `f4109ee80bd98d13e1d99371f4255aade0dd748f70e0bedf5300029f37e844a5`.
  Logs and inspection are in `[TEMP]`,
  `[TEMP]` and
  `[TEMP]`. Release acceptance and
  publication prerequisites remain as recorded above.

### Native and live acceptance of the committed candidate (2026-11-09)

- Qualified clean commit `d0191c4db4ecb7bee3a08e1abd200d7cc108a9ac` from an
  isolated checkout. `make install`, `make check` and `make build` passed there:
  191 Worker, 32 dashboard, 961 Python/tooling and 393 conformance tests, with
  the previously documented three native Windows and 36 capability skips.
  The untracked handoff and private acceptance credentials were excluded.
- Exported one clean, hash-bound native candidate shared by all three systems:
  - ZIP: `eb70ac4d12a96f43f06f2d6238c2764e5945ebfcf4c6b6cdd4f5fcba63dde79e`;
  - source tree: `28a3d045c577bbfb2622aedb784d5bef0dd7ca666d7d1f14423fa957d0c686e5`;
  - wheel: `b542c743a98d08f46c736fe7206e57ec12dc03d4d3fc270a84b1f3a7697790b9`;
  - sdist: `309148f6c2f4e4597533a815118d63614c033b2c59897c78a88f390978671cf8`.
  These artifacts supersede the earlier candidate builds. All native reports
  verify this exact ZIP, source commit/tree and wheel before executing tests.
- Native installed-wheel acceptance passed on macOS arm64/Python 3.12.12 and
  Ubuntu 24.04.4 aarch64/Python 3.12.3: each 868 passed and three expected
  Windows-only skips. Windows 11 Pro build 26200 ARM64, using Python 3.12.12
  x64 under emulation, passed 865 tests with six expected skips. Every
  installed-wheel/no-Node probe passed. Both Windows Task Scheduler parser
  modes preserved non-ASCII paths; no task was registered or worker left
  running. Prerequisites stayed in isolated temporary environments; Windows
  execution policy, registry and global PATH were unchanged.
- The first Windows full run recorded 862 passed, three timeouts and six
  expected skips: a one-second requester wait and both 30-second Scheduler
  subprocesses. Preserved that failed report and separate diagnostics. A full
  unchanged rerun with closed stdin after host servicing settled passed all
  871 cases, including the three earlier failures. ZIP, source, wheel, tests,
  exclusions and all time limits stayed unchanged. Host load and cache state
  also changed, so the evidence does not establish a single cause.
- Bootstrapped a new isolated Worker from the verified published `0.1.0`
  wheel, corroborated against PyPI release metadata, then upgraded it from
  the exact installed candidate. The full held task, admin/scoped credentials
  and hourly statistics survived. Snapshot, atomic reply and stale-ID fencing
  passed. Real R2 rejected wrong signed Content-Length with 403 and no object;
  correct PUT/GET, SHA-256 and a 1 MiB + 17-byte public-helper round trip passed.
- A macOS `Store` submitted a blob-backed request to a Linux `WorkerLoop`.
  Linux verified the input, uploaded the result and atomically replied. macOS
  verified the 262,198-byte result, reopened its durable inbox and confirmed
  server acknowledgement. The temporary Worker and run identities were
  removed. The dedicated test bucket and seven-day lifecycle remain unchanged;
  test objects are retained under that expiry rule. The Windows VM was
  returned to its original suspended state after all evidence was collected.
- A fresh independent Astra high-effort audit verified archive/source/wheel
  bindings, report/JUnit consistency, real upgrade and transfer assertions,
  cross-machine execution and retained failure history. Its initial Windows
  blocker was resolved by the successful full unchanged rerun; no actionable
  acceptance gaps remain. Retention safeguards and a recursive actual-secret
  scan excluded credentials, private state and the untracked handoff.
- Durable evidence is retained under
  `python/dist/acceptance-0.2.0-d0191c4/`, including an `evidence.zip` containing
  95 public evidence files plus their manifest. Its SHA-256 is
  `6444d8c9f6868b5001ed600944704458fc510d0625e8ea7750ea52403bc07635`.
  The tracked [acceptance summary](acceptance/0.2.0.json) records platform
  details, counts, skips, artifact identities, live checks and first-run
  failures. This evidence-only update does not alter qualified package/build
  inputs. Release-note finalization, merge/tag and publication remain separate.

### FluxShot Editor API review follow-up (2026-11-09)

- Addressed the [FluxShot review of PR #8](https://github.com/provos/tasklease/pull/8#issuecomment-6756255222).
  Blob helpers accept optional `total_timeout`, checked against monotonic time
  through upload hashing, signing response bodies and blob body chunks, and
  before committing downloads. Signing and transfer HTTP phases use the
  remaining budget. This is cooperative: trickled response headers can keep
  HTTPX inside a request indefinitely, and blocking filesystem calls/custom
  transports cannot be interrupted. Hard cutoffs require process supervision.
- Blob failures retain safe HTTP status, timeout category, or OS errno and
  standard system description; untrusted exception messages, filenames and
  transfer exception chains remain suppressed. Signing refusals retain their
  typed API cause. `FakeBoard` exposes a fresh `blob_transport()`, public
  `blob_base_url`, frozen `BlobPutGrant` records in detached read-only
  `put_grants`, and an explicit `overwrite_blob()` corruption hook. Documented
  mutable clock advancement needs no new setter. The Worker's 60-second empty
  poller update throttle remains unchanged.
- `WorkerControl(..., on_second_signal=cleanup)` invokes a fast optional
  callback at most once before forced exit. Exit still happens if cleanup
  raises; another signal during cleanup exits immediately. Regression coverage
  includes real POSIX signals as well as callback exceptions and reentry.
- Simplify reuse, quality and efficiency passes completed, including the
  revised signing path. Two fresh independent Astra high-effort reviews found
  that signing response bodies could trickle past the original deadline checks.
  Added streaming checks and a regression that stops after four of 80 chunks;
  both reviewers independently rechecked the correction and reported no
  remaining actionable findings. Focused client/blob tests: 167 passed.
- Final `make check` passed: 191 Worker, 32 dashboard, 1,005 Python/tooling
  and 393 conformance tests, with three native Windows and 36 capability skips.
  Dependency policy/audit, generation, formatting, lint and strict mypy passed.
  `make build` passed; wheel/sdist source parity was verified for all four
  changed runtime modules, with no handoff or private credentials packaged.
- A fresh macOS installed-wheel environment with locked dependencies passed
  912 runtime tests and three expected Windows-only skips, plus the no-Node
  package/resource probe. This precommit regression bundle records dirty source
  based on `16f1792`; it is not clean-commit release qualification. Build hashes:
  - wheel: `3d06c1a58926c9c2b36cecb2aa19854f4c5207adfd518ce4e38d679b117ed4e0`;
  - sdist: `322719724f83a651b848ed9d0f89bfdf1bbbcdb540426a02ee59191b55875263`.
  Logs, artifact inspection, exported source/wheel and macOS report/JUnit are
  retained under `python/dist/validation-0.2.0-fluxshot-review/` with SHA-256
  manifest. Earlier native Linux/Windows, live R2/upgrade and cross-machine
  acceptance remains bound to `d0191c4`. Refresh affected acceptance for the
  final release candidate; publication and dated release notes remain separate.

### Acceptance refreshed for `8e30da0` (2026-11-09)

- Qualified clean commit `8e30da0ab66c8a7416ae2ee3a49f1d9f805c2afd` in an
  isolated checkout with `make install`, `make check` and `make build`.
  Dependency policy/audit, generation, formatting, lint and strict types passed;
  191 Worker, 32 dashboard, 1,005 Python/tooling and 393 conformance tests passed,
  with the expected three Windows-only and 36 backend-capability skips.
- Bound all platforms and live checks to the same clean source and artifacts:
  - ZIP: `8f0c26ef16b526ceb7dcaa5c2d3858fbc2045e10a8c9f1f9edf94ed5f9b1f040`;
  - source tree: `2edb237c4c32429fb2cef4847b471b59c7e5a72b1fc5f459dda276a6cbda4dbd`;
  - wheel: `849ccd17851ee76141cec94396eed0fad2bde03670cff5ec3d55399475397a94`;
  - sdist: `c9461f58cf6393c70d8e67593431ceb7ef12fc7f59740fb937145c730707bd47`.
  Package/source parity, metadata, licenses and bundled assets were inspected.
- Fresh installed-wheel/no-Node acceptance passed on macOS arm64/Python 3.12.12
  and Ubuntu 24.04.4 aarch64/Python 3.12.3: 912 passed, three expected Windows-only
  skips each. Windows 11 Pro build 26200 ARM64 with Python 3.12.12 x64 emulation
  passed 907 tests with eight expected OS skips on its first full attempt.
  Both native Task Scheduler Unicode-string/UTF-8-file parsers and native file
  sharing tests passed. Test limits/exclusions were unchanged, no task was
  registered, PowerShell remained Restricted, and no candidate worker remained.
  The Windows VM was restored to its original suspended state.
- Verified the prior `0.1.0` wheel against fresh PyPI metadata, bootstrapped a
  unique guarded-absent Worker, then upgraded the same Worker using the exact
  installed candidate. Admin/scoped credentials, the complete held task and
  hourly statistics survived. Snapshot, atomic reply and stale-ID fencing passed.
  R2 rejected wrong signed Content-Length with 403 and no object; correct raw
  PUT/GET and SHA-256 passed. Public helpers round-tripped 1 MiB + 17 bytes with
  explicit 60-second total budgets.
- A macOS `Store` submitted a real blob-backed request to the Linux
  `WorkerLoop`; Linux verified the input, uploaded its result and atomically
  replied. macOS verified all 262,198 output bytes, reopened the durable inbox
  and confirmed server acknowledgement. Both machines used the native-verified
  installed wheel and explicit helper budgets. Matching request IDs and hashes
  bind requester/worker reports; the Linux scoped credential file was removed.
- Preserved an expired-OAuth 401 preflight and the initial Cloudflare 10007
  propagation error after upload. Ordinary session refresh and a retry of the
  same run-owned Worker succeeded. No alternate Worker was orphaned. Temporary
  identities were revoked and Worker deletion verified by API 404. Existing
  bucket/lifecycle rules remain unchanged; test objects retain seven-day expiry.
- Retained 78 public files plus their SHA-256 manifest in
  `python/dist/acceptance-0.2.0-8e30da0/evidence.zip`, including the source export,
  candidate wheel/sdist, prior published wheel/provenance, native reports/JUnit,
  commands, cross-machine scripts and failed attempts. Archive SHA-256:
  `ed94a8928e1f6492d72875c56afdd3aa362ccfb78bdd555c0a9d82f2d9dc21e5`.
  Recursive actual-secret scanning excluded credentials/private state; the
  handoff document is absent and was deleted from the working checkout as
  requested. The [acceptance summary](acceptance/0.2.0.json) now qualifies
  `8e30da0`; earlier evidence remains historical. This evidence update changes
  no qualified package/build inputs. Release-note finalization, merge/tag and
  publication remain separate.
- A fresh independent Astra high-effort audit verified all 419 source-export
  payload entries, package bytes/metadata, native JSON/JUnit and expected skips,
  live upgrade/R2 assertions, cross-machine execution, cleanup and final retained
  archive/summary bindings. It also reviewed the actual-secret scan safeguards
  without accessing private credentials. No outstanding acceptance findings
  remain; prior `d0191c4` results were not used to qualify this candidate.

### 0.2.0 publication (2026-11-09)

- Finalized the dated changelog, then squash-merged PR #8 as
  `a0bff8d815b489659a684f39f541f1c39f5f0a27` and created annotated tag `v0.2.0`.
  The merge tree matches the checked release-notes commit. Only documentation
  changed after accepted `8e30da0`; package, service, test, build and dependency
  sources are unchanged. Clean `make install`, `make check` and `make build`
  passed again after release-note finalization.
- The [build-only rehearsal](https://github.com/provos/tasklease/actions/runs/42745964694)
  succeeded; its distributions were inspected before dispatching the
  [successful trusted publication](https://github.com/provos/tasklease/actions/runs/42746347814).
  The publishing run independently passed dependency policy/audit, generation,
  formatting, lint/types, 191 Worker, 32 dashboard, 1,005 Python/tooling and
  393 conformance tests, with the expected three and 36 skips, before rebuilding
  and uploading through OIDC with attestations.
- Fresh PyPI metadata and downloads match that publishing run's distributions:
  - wheel: `3736e042da80adaca05fa68c8e269555fb2016fdb1a57b05c04c0af69b02e778`;
  - sdist: `f60662c5ebe7461c41ffdd99a8cc31e0a263f0384279b22f93193f8e27045f27`.
  Wheel/sdist package bytes and metadata were inspected. Compared with the
  accepted wheel, rebuilt differences are limited to generated bundle README
  timestamps, source-path comments/map paths and their RECORD hashes. Worker
  executable text after comment normalization, source-map contents/mappings,
  Python modules, dashboard, metadata, licenses and templates match acceptance.
- Exported clean tagged source with the verified publishing-run resources and
  actual downloaded PyPI wheel. Post-publication ZIP SHA-256 is
  `f3916a8cedb5d4ff5549b8b73330077c2ee1a46e36289ce96dfe165fc804f29a`;
  tree SHA-256 is `4df48c15b662269156a2cf4b5adaefad8827dec1c20d704792f80f78e1dc961d`.
  Fresh environments on all three platforms installed exact `tasklease==0.2.0`
  from PyPI, separately from dependencies retaining a seven-day age cutoff.
  `tl --version`, `tl --help`, isolated no-Node probes, all packaged byte checks
  and native runtime tests passed: macOS/Linux each 912 with three expected
  Windows-only skips, Windows 907 with eight expected OS skips. Both native
  Task Scheduler parser modes passed; no task was registered or worker left.
- Preserved macOS's initial resolver failure to find the newly published
  version. A fresh uncached run outside the checkout passed with unchanged tests
  and limits. Automatic Windows VM idle pauses delayed orchestration/transfers;
  its idle-pause optimization was temporarily disabled for retrieval, then
  restored to enabled and the VM returned to its original suspended state.
  PowerShell stayed Restricted. All native tests passed without weakened limits.
- Deployed a new guarded-absent isolated Worker from the fresh PyPI installation,
  verified exact installed package bytes and service version `0.2.0`, and passed
  task create/lease/consume, wrong signed-size 403/no-object rejection, raw R2
  SHA-256 and a 1 MiB + 17-byte helper round trip with explicit 60-second budgets.
  The temporary identity was revoked and Worker deletion verified by API 404;
  existing bucket/lifecycle rules remain unchanged, with test objects under
  seven-day expiry. No upgrade of another operator's service was required.
- Created the [GitHub Release](https://github.com/provos/tasklease/releases/tag/v0.2.0)
  after successful checks using the exact finalized changelog text. Retained
  98 public evidence files plus a SHA-256 manifest in
  `python/dist/publication-0.2.0-a0bff8d/evidence.zip`; archive SHA-256 is
  `0e16379f69af3763e7e0739db1e320b2053097413b78619e296c6cfdedb02f84`.
  Recursive actual-secret scanning excluded private credentials/state. The
  [publication summary](acceptance/0.2.0-publication.json) records tag/commit,
  workflow identities, published hashes, native results, diagnostics and cleanup.

## 0.3.0 acceptance and publication (2026-11-10)

- Release commit `cfaecf3a9747dd0704d8101d5d46b8faa483ba8e` includes the
  operator setup fixes from PR #10. Clean `make install`, `make check` and
  `make build` passed, including 191 Worker, 32 dashboard, 1,060 Python/tooling
  and 393 conformance tests. The Python and conformance suites had three and
  36 expected skips, respectively. Wheel and sdist inspection verified
  package metadata, licenses, notices, dashboard and Worker resources.
- The installed candidate wheel passed 967 native tests on macOS and Linux
  with three expected skips each, and 952 on Windows with 18 expected skips.
  Windows passed both native Task Scheduler parser modes and the file sharing
  test. The isolated upgrade from published 0.2.0 preserved the exact held
  task, identity credentials and statistics. Operator CLI setup, stale ID
  fencing, real R2 signed-size enforcement and the macOS-to-Linux durable
  blob request/reply passed. See the [candidate report](acceptance/0.3.0.json).
- The annotated `v0.3.0` tag identifies the accepted commit. Both the
  [build-only rehearsal](https://github.com/provos/tasklease/actions/runs/42898265420)
  and [trusted publishing run](https://github.com/provos/tasklease/actions/runs/42898779319)
  succeeded. PyPI's wheel and sdist matched the publishing artifacts byte for
  byte. Comparison with the candidate wheel accounted for generated
  timestamps, source paths and their RECORD entries.
- Fresh PyPI installations passed the same native test counts and the
  installed-package probes without Node. Initial package index lookups on
  Linux and Windows could not resolve 0.3.0. Both passed in fresh environments
  using the SHA-256-pinned wheel URL from PyPI. The published package also
  passed an isolated live deployment, task flow, signed-size rejection and
  real R2 file transfers.
- Temporary identities were revoked and both isolated Workers returned API
  404 after deletion. Test blobs expire under the existing seven-day lifecycle.
  The Windows VM was returned to its suspended state with idle pausing enabled.
  The [GitHub Release](https://github.com/provos/tasklease/releases/tag/v0.3.0)
  uses the finalized changelog text.
- The [publication report](acceptance/0.3.0-publication.json) records the
  published distribution hashes, native results and cleanup. The local archive
  `python/dist/publication-0.3.0-cfaecf3/evidence.zip` contains 156 files plus
  a SHA-256 manifest and passed recursive credential scanning. Its SHA-256 is
  `b233fe08a9d6e1d0bc1359cf92f2e56706c6fd20a66144ee785c497c749c1f67`.

## 0.4.0 acceptance and publication (2026-11-12)

- Release commit `158a288faf539c899a9d758110d5639d1cc437e2` adds long-poll
  Own from PR #11. Clean `make install`, `make check` and `make build` passed,
  including 213 Worker, 32 dashboard, 1,128 Python/tooling and 415
  conformance tests. The Python and conformance suites had three and 36
  expected skips, respectively.
- The installed candidate wheel passed 1,035 native tests on macOS and Linux
  with three expected skips each, and 1,020 on Windows with 18 expected skips.
  The Windows VM refused every outbound connection, so its dependencies came
  from a wheelhouse resolved on the host under the same seven-day cutoff; no
  guest setting was changed.
- Live checks reused the acceptance Worker: it was redeployed from published
  0.3.0 and upgraded in place, so a fresh bootstrap from the prior release
  was not repeated. The upgrade preserved a task held for an hour, identity
  credentials and statistics, and stale IDs stayed fenced. The new client
  against 0.3.0 raised `WaitUnsupported` naming 0.3.0 and worked with
  `wait_seconds = 0`; the 0.3.0 client worked against 0.4.0. An empty long
  poll answered after 5.2 s, a task created during a held poll was picked up
  0.14 s later, and the R2 file helpers round-tripped. See the
  [candidate report](acceptance/0.4.0.json).
- The annotated `v0.4.0` tag identifies the accepted commit. Both the
  [build-only rehearsal](https://github.com/provos/tasklease/actions/runs/43348653149)
  and [trusted publishing run](https://github.com/provos/tasklease/actions/runs/43349215299)
  succeeded. PyPI's wheel and sdist matched the publishing artifacts byte for
  byte. The rehearsal wheel differed from the candidate only in the bundle's
  source-path comments, its source map, a build timestamp and RECORD.
- Fresh PyPI installations passed the same native test counts on Linux and
  Windows; Windows installed the PyPI wheel offline after a SHA-256 check. On
  macOS the local safe-chain `uv` shim withholds versions younger than its
  minimum age, so the native suite was not rerun from the index. A macOS
  PyPI install was verified byte for byte against the published wheel and
  ran a verified deployment of the acceptance Worker, including its task and
  R2 checks.
- Temporary identities were revoked; the acceptance Worker runs 0.4.0. The
  fluxshot service `[APPLICATION_SERVICE]` runs the 0.4.0 service built from PR #11's
  head, whose service code matches the release. The
  [GitHub Release](https://github.com/provos/tasklease/releases/tag/v0.4.0)
  uses the finalized changelog text.
- The [publication report](acceptance/0.4.0-publication.json) records the
  published distribution hashes, native results and cleanup. The local archive
  `python/dist/acceptance-0.4.0-158a288/evidence.zip` contains 76 files plus
  a SHA-256 manifest and passed credential scanning against the actual
  private values. Its SHA-256 is
  `90956da3836d3c58dc71873e4826aa582b4cfd4d5bdb1d5b9ebfef5d545e5c65`.

## 0.4.1 acceptance and publication (2026-11-12)

- Release commit `09a7e9fc1d78e87b356e708f2a7db57a258d7b17` adds `Store.poll`
  from PR #14. Clean `make install`, `make check` and `make build` passed,
  including 213 Worker, 32 dashboard, 1,138 Python/tooling and 415
  conformance tests, with three and 36 expected skips. PR #15 was
  squash-merged as `1cd72dad10917c4435e35ad95d46bef266a7a103`, whose tree is
  identical to the candidate's; the annotated `v0.4.1` tag identifies it.
- The installed candidate wheel passed 1,045 native tests on macOS and Linux
  with three expected skips each, and 1,030 on Windows with 18 expected
  skips. The Windows VM has no outbound network, so its dependencies came
  from the 0.4.0 wheelhouse resolved on the host under a seven-day cutoff. A
  first Windows run was cut off when Parallels paused the VM; the rerun in a
  fresh folder is the one recorded.
- Live checks reused the acceptance Worker: it was redeployed from the
  published 0.4.0 wheel (SHA-256 checked against PyPI) and upgraded in place.
  The upgrade preserved a task held for an hour, identity credentials and
  statistics, and stale IDs stayed fenced. `Store.poll` held and took a task
  created during its wait on the 0.4.0 service (0.40 s after Create) and on
  0.4.1 (0.27 s); its empty held polls returned `DrainResult(0, True)` after
  about 5.1 s. Long poll answered empty after 5.0 s and picked up a task
  0.10 s after Create, the R2 helpers round-tripped, and the 0.4.0 client
  worked against 0.4.1. A first attempt failed with `TransportError` while
  issuing its second identity just after the 0.4.0 deploy; that run's one
  identity was revoked and the full run repeated. See the
  [candidate report](acceptance/0.4.1.json).
- Both the
  [build-only rehearsal](https://github.com/provos/tasklease/actions/runs/43380389821)
  and [trusted publishing run](https://github.com/provos/tasklease/actions/runs/43380791520)
  succeeded. PyPI's wheel and sdist matched the publishing artifacts byte for
  byte. The rehearsal wheel differed from the candidate only in the bundle's
  source-path comments, its source map, a build timestamp and RECORD.
- Fresh PyPI installations passed the same native test counts on Linux and
  Windows; Windows installed the PyPI wheel offline after a SHA-256 check. On
  macOS the local safe-chain `uv` shim withholds versions younger than its
  minimum age, so the native suite was not rerun from the index; the PyPI
  wheel, verified byte for byte, was installed fresh and ran a verified
  deployment of the acceptance Worker.
- Temporary identities were revoked; the acceptance Worker runs 0.4.1. The
  fluxshot service `[APPLICATION_SERVICE]` stays on 0.4.0, since 0.4.1 needs no
  service upgrade. The
  [GitHub Release](https://github.com/provos/tasklease/releases/tag/v0.4.1)
  uses the finalized changelog text.
- The [publication report](acceptance/0.4.1-publication.json) records the
  published distribution hashes and native results. The local archive
  `python/dist/acceptance-0.4.1-09a7e9f/evidence.zip` contains 46 files plus
  a SHA-256 manifest and passed credential scanning against the actual
  private values. Its SHA-256 is
  `d65c842456f26885a85152d77f840982b0e83ff8caf6923855393c3ba51e1ff4`.

## 0.5.0 initial candidate acceptance (2026-11-15; superseded)

- PR #19 was squash-merged as `dffbd2cc19cb0dd99084a78051a395014b711f73`
  and its branch deleted. The accepted release commit is
  `cb036405e49c51ed56a8aef1f3910d0ab4b06e2e`, tagged `v0.5.0`.
  The release requires the coordinated service/client upgrade documented in
  [releasing.md](releasing.md#upgrade-from-04x-to-050).
- Clean `make install`, full `make check` and `make build` passed. After the
  native Windows fix, full checks passed again: 222 Worker, 47 dashboard,
  1,179 Python/tooling and 441 conformance tests, with three and 36 expected
  skips. The locked dependency graph was unchanged. The wheel and sdist
  passed metadata, license, resources, RECORD and private-path inspection.
- Initial Windows acceptance found a real MAX_PATH failure while archiving a
  duplicate reply: the destination fit, but the staging filename repeated its
  full name and exceeded the limit. The fixed short staging prefix preserves
  exclusive same-directory publication and existing cleanup. A regression
  exercises a 250-character destination. Simplify review and an independent
  Astra review at high effort found no remaining issues.
- The rebuilt installed wheel passed 1,086 native tests on macOS and Linux
  with three expected skips each, and 1,071 on Windows with 18 expected skips.
  All ran the installed-wheel/no-Node resource probe. Windows also passed
  Task Scheduler COM XML parsing without registering a task. Its dependencies
  came from the existing seven-day-qualified offline wheelhouse; interrupted
  setup attempts and the original failing report remain in the evidence.
- A new isolated Worker was bootstrapped from the SHA-256-verified published
  0.4.1 wheel and upgraded to 0.5.0. Held work, credentials and statistics were
  preserved; legacy tasks remained usable and ineligible for creator Cancel.
  Both compatibility directions, creator Cancel after Own without own scope,
  post-Consume cancellation refusal, duplicate archiving, payload forgery
  isolation, signed-size rejection and real R2 helper transfers passed.
  A macOS requester and Linux worker also exchanged a 128 KiB+17 blob/reply.
  These checks ran before the local staging-name fix; comparison proves the
  final wheel's executable service/dashboard assets are byte-identical.
- All temporary identities were revoked, the run-owned Worker was deleted
  with API 404 verification, and the existing acceptance-only bucket and its
  seven-day lifecycle were unchanged. Remote temporary credentials were
  removed. No production service or client profiles were upgraded.
- The [candidate report](acceptance/archive/0.5.0-pre-idempotency.json) records hashes, commands,
  native skips and live results. The retained local archive is
  `python/dist/acceptance-0.5.0-cb03640/evidence.zip`, SHA-256
  `067b647eac0eb5a41f7610a401fb989646ecefcc8a454d05485bb2a5b6d762c7`.
  It contains 70 evidence files and a hash manifest; recursive scanning of
  1,325 files/archive members against actual credentials passed.
- The [build-only rehearsal](https://github.com/provos/tasklease/actions/runs/43730362978)
  passed; its publish job was skipped. Its wheel and sdist match the candidate
  apart from source-path comments/maps, the bundle README timestamp and RECORD.
  Artifacts and the workflow log are retained in the evidence archive.
- **Publication is on hold at the user's request.** No publishing dispatch or
  GitHub Release was created. The accepted `v0.5.0` tag remains in place;
  publication requires renewed authorization.

## UUIDv7 Create idempotency implementation (2026-11-15)

- [PR #21](https://github.com/provos/tasklease/pull/21) implements
  [create-idempotency.md](create-idempotency.md) for the held 0.5.0 release.
  Its candidate is `8b7ed782ce6a9297c2c640222004ec838be9c76f`.
  Optional canonical UUIDv7 keys are scoped to domain and creator; the first
  accepted request wins for seven days from service acceptance. Replay keeps
  the original origin after Own, Consume, Delete or Cancel. Local replay keeps
  the first saved intent and timestamp while validating its domain.
- The contract/service, Python/runtime, and integration/documentation stages
  each passed simplify reuse, quality and efficiency review plus independent
  Astra review at high effort. Full `make check` and `make build` passed:
  239 service, 47 dashboard, 1,222 Python/tooling and 489 conformance tests,
  with three and 36 expected skips. Shared conformance exercised both SQLite
  and FakeBoard, including lost Create responses and replies drained before
  local intent publication. No dependency or package-version changes were made.
- The clean candidate export contains 475 files, SHA-256
  `db6c9252e6ab700c05d5fbc8d5c7d98fa4cb065040230b2ab63b0a4c6fb112fa`.
  Wheel/sdist metadata, license, RECORD, resources, README and private-path
  inspection passed. macOS installed-wheel acceptance passed 1,127 tests with
  three expected skips and the no-Node probe. Linux passed the same counts in
  Docker Desktop's Linux aarch64 VM using a container filesystem and existing
  image `sha256:f1ec535b79003d491fd9d60a223904a31e0032cca185cf1e0c8694bef863c7b1`.
  The usual Spark hostname was unavailable in DNS. The run-owned container was
  removed. This records the actual Linux environment rather than a Spark run.
- An isolated, guarded Worker was bootstrapped from the verified published
  0.4.1 wheel and upgraded from the exact installed candidate wheel. Held work,
  credentials and statistics survived; origin fencing, cancellation, duplicate
  reply archiving, forgery isolation and real R2 transfers passed. New live
  checks passed concurrent keyed Creates, first-request-wins behavior,
  creator isolation, replay after Own/Consume/Cancel and already answered Store
  recovery. The new client diagnosed a prior service's unknown key field, and
  the old client tolerated new service metadata. All temporary identities were
  revoked, the run-owned Worker was deleted with API 404 verification, and the
  existing acceptance bucket and lifecycle were unchanged.
- At the user's request, the persistent
  [acceptance service](https://service.example.invalid/v1/version)
  was also upgraded from 0.4.1 to this exact candidate wheel and left running
  0.5.0. Its held task, scoped credential and statistics survived the upgrade.
  The deployment probe, origin/idempotency checks, real R2 transfers and 14
  shared conformance scenarios passed against it. The remote scenarios include
  lost responses, replay across task lifecycle transitions, creator isolation,
  cancellation, duplicate archives and direct/confused-deputy forgeries.
  Test tasks and identities were removed; the final identity count is zero,
  matching preflight. The original admin credential still authenticates and
  the existing bucket and lifecycle are unchanged. R2 test objects expire
  under the existing seven-day rule. The report and sanitized logs are included
  in the retained evidence below.
- After the Windows 11 VM resumed, the exact candidate passed native acceptance:
  1,112 tests passed, 18 expected skips, and no failures or errors. The installed
  wheel/no-Node probe and Task Scheduler COM XML parsing passed; no task was
  registered. Dependencies came from the existing age-qualified offline
  wheelhouse. Source commit, ZIP and wheel hashes match the candidate above.
  The [acceptance report](acceptance/archive/0.5.0-idempotency-candidate.json) now records all native
  and isolated service checks as passed, and the PR is ready for review.
  At this checkpoint, publication remained on hold; `v0.5.0` still identified
  `cb036405e49c51ed56a8aef1f3910d0ab4b06e2e`. The final tag transition is recorded below.
  No publishing workflow or GitHub Release was created for this revision.
- Evidence is retained in
  `python/dist/acceptance-0.5.0-idempotency-8b7ed78/evidence.zip`, SHA-256
  `2e52df5503d89841d591003ba7f12b8ab2440b5941b6e497935fd13e5f153f61`.
  It contains 55 files and a hash manifest. Recursive scanning of 702 files
  and archive members against actual credentials passed; private state is excluded.

## 0.5.0 final release preparation (2026-11-15)

- PR #21 now includes the Migration 4/deployment-probe clarification and was
  squash-merged as `087f25306a941755c624df98b1321ff82916a114`; its remote and
  local feature branches were deleted. The unpublished annotated `v0.5.0` tag
  was replaced from `cb03640` to this merge commit, using a lease on the old
  remote tag object. PyPI 0.5.0 and a GitHub Release were both absent before
  replacement. Publication remains on hold.
- A tracked-tree comparison with qualified candidate
  `8b7ed782ce6a9297c2c640222004ec838be9c76f` found only three changed metadata
  documents: `docs/acceptance/0.5.0-idempotency.json`, `docs/releasing.md`, and
  this log. All other tracked bytes and file modes match, so the package/build
  inputs and completed native/live acceptance carry forward. The comparison
  digest is `1509bd916c62296264ae34dea9344f0ac9e0faf196125ca751cc3811409b96a0`.
- [0.5.0.json](acceptance/0.5.0.json) is the canonical release report and records
  the final tag commit separately from its qualified candidate. Earlier reports
  are preserved as [the initial candidate](acceptance/archive/0.5.0-pre-idempotency.json)
  and [the idempotency candidate](acceptance/archive/0.5.0-idempotency-candidate.json).
- The new [build-only rehearsal](https://github.com/provos/tasklease/actions/runs/43754000171)
  passed `make install`, `make check` and `make build` from the corrected tag.
  The log confirms checkout of `087f253`; the publishing job was skipped.
  Its distributions passed metadata, license, RECORD, resource and source
  comparisons. Differences from the qualified candidate are limited to Worker
  source-path comments, source-map paths, its README timestamp and RECORD.
- A fresh installation of the exact rehearsal wheel passed the installed-byte,
  no-Node resource and four-startup-template probes, plus UUIDv7 Create replay
  and post-Cancel replay smoke checks. Distribution SHA-256 values:
  - wheel: `4029df4e3c3c361125bde22a2abe0ba2087933d534dbc2f4ab189d81b6c9cd5e`;
  - sdist: `a830f1ae2e7f0eb77c94be8c3d5ca52b34c736f6287e3b887253647a3d8b0a40`.
- Final artifacts, matching changelog notes, a release manifest, `SHA256SUMS`
  and evidence are retained in `python/dist/release-0.5.0-087f253/`.
  The final evidence ZIP contains 18 files plus a hash manifest, including the
  complete qualified-candidate evidence. SHA-256:
  `4250ec4f73f287676a428bad7ce431474947a8570d2806d9fecef8eacceeadab`.
  Recursive scanning of 843 files/archive members against 53 actual credential
  values passed; private state is excluded. No PyPI publishing dispatch or
  GitHub Release was created during final preparation.

## 0.5.0 publication (2026-11-15)

- The user authorized publication. The [publishing workflow](https://github.com/provos/tasklease/actions/runs/43758321303)
  passed its build and publish jobs and uploaded 0.5.0 through PyPI Trusted
  Publishing. Its log confirms checkout of tagged commit
  `087f25306a941755c624df98b1321ff82916a114`. The published tag is fixed.
- Both [PyPI distributions](https://pypi.org/project/tasklease/0.5.0/) match that
  publishing run byte for byte. Metadata, license, RECORD and resource checks
  passed. Compared with the qualified candidate, the only changes are Worker
  source-path comments, source-map paths, its README timestamp and RECORD;
  Python, dashboard and executable Worker code match. SHA-256 values:
  - wheel: `24b14ea998ed91253271d1c386662e669cf7f23b3fb79569a4a83aed4efc0b4d`;
  - sdist: `1be615c7540a101146461731a2f2d2534866112ef9254e3a1037e430f27c6dcb`.
- Fresh installs of the SHA-256-verified PyPI wheel passed on macOS, Linux
  (Docker Desktop Linux VM) and Windows 11. Each verified exact installed bytes,
  CLI version/help, dashboard and Worker resources, four startup templates,
  no-Node operation and offline UUIDv7 retry/cancel behavior. Windows additionally
  passed native Task Scheduler COM XML parsing; no task was registered.
  Runtime dependencies were age-qualified; Windows used the existing offline
  wheelhouse. Full native runtime suites were already qualified and were not
  repeated for publication.
- A fresh macOS PyPI installation deployed a new, guarded isolated Cloudflare
  Worker. Built-in origin/idempotency and R2 probes, concurrent keyed Creates,
  creator isolation, lifecycle replay, cancellation, duplicate archives,
  forgery isolation and a 1 MiB + 17 byte public-helper R2 round trip passed.
  No tasks remained, test identities were revoked, and the run-owned Worker
  was deleted with API 404 verification. The existing acceptance bucket and
  lifecycle were unchanged; test objects expire under its seven-day rule.
- The [GitHub release](https://github.com/provos/tasklease/releases/tag/v0.5.0)
  is published with the matching changelog notes, exact PyPI wheel/sdist and
  distribution checksums. All attached files were downloaded and compared
  before publication. The upgrade link targets the fixed release tag.
- [The publication report](acceptance/0.5.0-publication.json) records the final
  results. Artifacts and evidence are retained in
  `python/dist/publication-0.5.0-087f253/`. The evidence ZIP contains 45 files plus
  a hash manifest, SHA-256
  `75fe13956e501a676ea9b4cebe02909bde6c9c96c43934e8ba88257f8b0a8fcf`.
  Recursive scanning of 166 files/archive members against 56 actual credential
  values passed; private state is excluded.


## Public evidence metadata cleanup (2026-11-15)

- Sanitized eight acceptance reports, two benchmark reports and earlier entries
  in this log. Local usernames/home and temporary paths, internal hostnames,
  Workers endpoints and infrastructure identifiers now use placeholders. Test
  counts, statuses, versions, commits and original artifact hashes are retained.
  The affected JSON reports explicitly identify themselves as public copies.
- Replaced only the [0.1.0 checks ZIP](https://github.com/provos/tasklease/releases/download/v0.1.0/tasklease-0.1.0-checks.zip)
  with a sanitized copy. Nested publishing logs, native JSON/JUnit reports and
  helper scripts were redacted, including all three JUnit hostnames. Each ZIP
  has a public manifest with its redacted member hashes and original ZIP hash;
  existing report hashes continue to describe original validation artifacts.
  Original ZIP SHA-256: `6d6f807adc4e147a66a93270ebe386aea2024ec2bacfdebf375ec5773e049ee1`.
  Public ZIP SHA-256: `64e476f43c2855ca1c33eb9be1c79e68b25bb3f748a2d01fe4b4a181086ecb35`.
  The replacement was downloaded and matched byte for byte. Release tags,
  PyPI distributions and GitHub wheel/sdist assets were not changed.
- Added `scripts/public_evidence.py` for future public report/log/ZIP exports
  and default metadata redaction for native JSON reports. The exporter handles
  nested ZIPs and UTF-16 Windows logs, shares discovered identifiers across
  logs, rejects package/binary inputs and unsafe member names, preserves the
  private original, and records hashes for the public copy. Raw diagnostic logs
  and exact source/wheel acceptance bundles remain private validation inputs.
  [The release guide](releasing.md#export-public-release-evidence) documents the
  required public-export and separate credential-review steps.
- Simplify reuse, quality and efficiency reviews completed. Confirmed findings
  around XML/shell metadata, result-word collisions, map-key collisions and
  cumulative nested-ZIP expansion limits were fixed and covered by regression
  tests. The focused acceptance-tool suite passed 47 tests. `make check` passed:
  239 service, 47 monitor, 1,236 Python/tool tests (three expected skips) and
  489 conformance cases (36 expected skips), with format/lint/type/dependency
  and generation checks passing. Public archive manifests and all 58 contained
  files were verified; all ten JSON reports retained their numeric/boolean,
  commit/version and digest results. Scanning the cleanup outputs against 62
  known actual credential values found no matches.
- This cleanup updates current reports and the public release asset. Earlier
  Git commits and existing clones retain the historical documents; no history
  was rewritten.

## 0.6.0 local release acceptance (2026-11-17)

Candidate `27a6cadd744f0649f264996cbbb3a816586f052b` was built from a
clean checkout. The 0.5.0 wheel used for comparison matched the published
PyPI SHA-256 (`24b14ea998ed91253271d1c386662e669cf7f23b3fb79569a4a83aed4efc0b4d`).
Both packaged Worker bundles ran locally with Wrangler against the same
persistent Durable Object storage.

| Worker | Service | Result |
| --- | --- | --- |
| Published 0.5.0 | 0.6.0 | Using an identity created on 0.5.0, the CLI consumed work queued before the upgrade, returned empty on the next poll, and woke for work posted during a long poll. Both replies preserved their origin IDs and payloads. A slow handler completed after four successful renewals of the same lease. |
| 0.6.0 | Published 0.5.0 | The CLI completed a single-topic echo. A multi-topic request reported the deployed 0.5.0 version and the 0.6.0 minimum. |
| 0.6.0 | 0.6.0 | A lease acquired before the upgrade remained renewable with the same ID and origin. A worker polling two topics consumed the oldest available task first, even with the newer task's topic listed first. |

- `make install`, `make build` and `make check` passed with Safe Chain.
  The dependency policy checked 301 registry versions and npm audit reported
  zero vulnerabilities. The service and dashboard passed 242 and 47 tests.
  Python/tooling passed 1,281 with 3 skips. Conformance, including the
  Hypothesis lifecycle tests, passed 520 with 37 skips.
- `make model-check` passed all five TLA+ configurations and rejected all
  six mutation controls. The multi-topic configuration explored 37,820
  distinct states.
- The installed-wheel acceptance runner verified the same wheel and source
  archive on all three platforms. macOS and Linux each passed 1,164 tests
  with 3 Windows-only skips. Windows passed 1,149 with 18 platform skips,
  including successful Task Scheduler XML and native file-sharing checks.
- Inspected package metadata, the license, bundled dashboard, Worker version
  and third-party notices in both distributions. The candidate artifacts and
  private test evidence are retained in
  `python/dist/acceptance-0.6.0-27a6cad/`.

| Artifact | SHA-256 |
| --- | --- |
| Wheel | `350dd713a9018d4f776a6e6b7fe8d23ed7efa2644ee3314722a9620e1ed149f8` |
| Source distribution | `e175ea456d7e8ce75e8f33bb471c97743e9b1b757515ae59a7490a20324a0c24` |
| Native acceptance ZIP | `59ba4de5c552c84936e964ab2c7e2eb215ead1c2dc683952864c4b9155642cc7` |
| Private evidence ZIP | `f72bb6310be7382b71b58e129691316e456a90693160945c5b3e70edf0c45cd4` |

The maintainer waived live Cloudflare/R2 acceptance as a prepublication
requirement after the local tests of both packaged service versions.

## 0.6.0 publication (2026-11-17)

- The annotated tag `v0.6.0` points to `106959969d3b3354fdf755c14938176d47e7a3ee`.
  Only the review log changed after the locally qualified candidate.
- The [build rehearsal](https://github.com/provos/tasklease/actions/runs/44202403653)
  and [trusted publishing run](https://github.com/provos/tasklease/actions/runs/44202988496)
  passed. Both builds matched the qualified distributions after accounting
  for build paths, the bundle generation timestamp and wheel RECORD checksums.
- Downloaded both [PyPI files](https://pypi.org/project/tasklease/0.6.0/)
  and compared their bytes to the publishing workflow artifacts. PyPI's
  provenance names the repository and workflow and contains the matching
  digest for each distribution. Downloaded and verified both files and
  `SHA256SUMS` from the [GitHub release](https://github.com/provos/tasklease/releases/tag/v0.6.0).
- Fresh installations of the PyPI wheel on macOS, Linux and Windows passed
  the version, CLI help, Worker bundle and dashboard checks. Live
  Cloudflare/R2 acceptance was waived before publication.

| Published distribution | SHA-256 |
| --- | --- |
| `tasklease-0.6.0-py3-none-any.whl` | `76533b90a0b4e396c689239494b892c399d8bf4eb27b50acd9746908fc1ad37a` |
| `tasklease-0.6.0.tar.gz` | `4d6e5bdcb9f8a24e82ed276305d418b9bbbfa9f25e0ae3c11a4998009418c65d` |

## 0.6.0 acceptance service upgrade (2026-11-17)

- Upgraded the persistent Cloudflare acceptance service from 0.5.0 to 0.6.0
  using the published PyPI bundle. The deployer's task and R2 checks passed.
  A separate `GET /v1/version` confirmed `service_version` was `0.6.0` and
  `protocol` was `v1`.
- A published 0.5.0 worker claimed and completed a single-topic task on the
  upgraded service. Its echo reply preserved the original `origin_id` and
  message, and the work queue was empty after completion.
- A published 0.6.0 worker requested `verify/any` followed by `verify/linux`.
  The `verify/linux` task had the earlier server creation timestamp. The
  worker completed it first while the newer `verify/any` task remained
  available, then completed the newer task on the next poll. Both echo replies
  matched their source tasks.
- The live worker checks ran in a dedicated test domain. The test queues were
  verified empty and the temporary identity was revoked.

## 0.7.0 candidate acceptance (2026-11-19)

Candidate `753efdc73e18da089bb14ea2ff1e05a54937211e` was built from a clean
checkout after [PR #25](https://github.com/provos/tasklease/pull/25) was
squash-merged. The version bump changed no locked dependency versions.

- `make install`, `make check` and `make build` passed. The dependency
  policy checked 301 registry versions and npm audit reported zero
  vulnerabilities. The service and dashboard passed 247 and 51 tests.
  Python and tooling passed 1,283 with 3 platform skips. Conformance passed
  520 with 37 expected backend and platform skips.
- `make model-check` passed all five configurations and rejected all six
  deliberately broken models.
- The exact candidate wheel and acceptance ZIP passed installed-wheel and
  no-Node checks on macOS, Linux and Windows. macOS and Linux each passed
  1,166 tests with 3 Windows-only skips. Windows passed 1,151 tests with 18
  platform skips, including passing Task Scheduler XML and native file-sharing
  checks.
- A loopback upgrade used the published 0.6.0 wheel, whose SHA-256 matched
  the GitHub release, and the 0.7.0 wheel against the same persistent local
  Durable Object data. The installed 0.7.0 client read the old snapshot.
  Queued work, its scoped credential, a held task and historical statistics
  survived the upgrade. A known first claim on pre-upgrade work contributed
  paired timings. The earlier claim on reclaimed legacy work remained unknown.
  The published 0.6.0 worker consumed the queued task and returned the expected
  echo with the original task origin.
- Inspected both distributions for name and version metadata, the Apache-2.0
  license, bundled Worker version, dashboard assets and third-party notices.
  The local distributions, release notes and checksums are staged for release.
  Private native reports and logs are retained separately from that archive.

| Candidate artifact | SHA-256 |
| --- | --- |
| Wheel | `6b6e48b3efdd5554c201a9e38f46451b160dc576d8c2a2a9458ab131d9a33ee2` |
| Source distribution | `a37c8262ca5b23b2376897f4cbe46fd5772ed7cd76310a80af53604af132d90d` |
| Native acceptance ZIP | `de879a750a4ab0d65e402802fba0074ad4dff0e4a7e8068ed326cd8aae8cf286` |
| GitHub release staging ZIP | `76695f8a9176c3bbd8ef657725668946cf63c47081c3a11183f66cccb5234dda` |

The exact candidate wheel upgraded the dedicated Cloudflare acceptance Worker
from 0.6.0 to 0.7.0. The preflight verified its separate Worker and bucket and
confirmed the existing seven-day retention rule. The task and R2 deploy probe
passed. In a dedicated test domain, scoped credentials, queued work, the held
lease and historical hourly statistics survived the upgrade. Completing the
held task recorded a paired latency sample. The published 0.6.0 worker
returned the queued echo with the original task origin. Live R2 rejected a
mismatched signed `Content-Length` and accepted and returned the exact bytes
for the signed length. The test queues were empty and the scoped identity was
revoked. Synthetic probe blobs are covered by the existing retention rule.

## 0.7.0 publication (2026-11-19)

- The annotated tag `v0.7.0` points to
  `4a50c802b78b7c05e0fac3ffabc6a67b796c54b1`. Only the review log changed
  after the qualified candidate commit.
- The [build-only rehearsal](https://github.com/provos/tasklease/actions/runs/44641647358)
  and [PyPI publishing run](https://github.com/provos/tasklease/actions/runs/44642355571)
  passed. Both builds matched the candidate's contents after normalizing
  Worker build paths and the bundle-generation timestamp. Each wheel's
  `RECORD` hashes were checked separately.
- Both [PyPI downloads](https://pypi.org/project/tasklease/0.7.0/) matched the
  publishing run byte for byte. Their PyPI provenance records named
  `provos/tasklease` and `workflow.yml`, and listed the expected SHA-256
  hashes. All three [GitHub release](https://github.com/provos/tasklease/releases/tag/v0.7.0)
  assets were re-downloaded and matched the verified PyPI files and the
  generated `SHA256SUMS`.
- Fresh macOS and Linux installations of the exact published wheel passed
  the CLI version, help, bundled dashboard and Worker checks with Node
  absent. Native Windows acceptance passed on the qualified candidate.
  The post-publication Windows reinstall is pending availability of the
  suspended test VM.

| Published distribution | SHA-256 |
| --- | --- |
| `tasklease-0.7.0-py3-none-any.whl` | `bda4f681b77dd9bc74bd654b89b6b8838f853150084f6e66171549a293209d4d` |
| `tasklease-0.7.0.tar.gz` | `8f7c18c3b21756aeed0641898dab5d66746034996a653abcfb77554761e07c16` |

## 0.7.1 candidate acceptance (2026-11-22)

Candidate `66858d1bee8b5ff750dfe6b00d589f80e1f8ad7b` was built from a clean
checkout after [PR #26](https://github.com/provos/tasklease/pull/26). The bump
changed no locked dependency versions or Worker source, protocol or storage
schema.

- `make install`, `make check` and `make build` passed. The first install
  encountered a missing file in the shared uv cache and passed with a fresh
  cache. The dependency policy verified 301 registry versions and npm audit
  found zero vulnerabilities. The service and dashboard passed 247 and 51
  tests. Python and tooling passed 1,309 with 3 platform skips. Conformance
  passed 520 with 37 expected backend and platform skips.
- `make model-check` passed all five configurations and rejected all six
  deliberately broken models. Both distributions passed metadata, license,
  bundled Worker and dashboard inspections, including each wheel `RECORD`
  hash and agreement between the packaged wheel and sdist files.
- The exact wheel and acceptance ZIP passed installed-wheel and no-Node
  checks on macOS and Linux (1,192 passed and 3 Windows-only skips each) and
  Windows (1,177 passed and 18 platform skips). Native Windows file sharing
  and both Task Scheduler COM parser tests passed. A native path probe
  verified the single-directory config path and existing Store location.
  Runtime tests verified the legacy config and token fallback. Private
  native reports and logs were retained with the candidate.
- The installed 0.7.1 wheel upgraded the separate Cloudflare acceptance Worker
  from 0.7.0. Its preflight confirmed the existing bucket, credentials and
  retention rule. The upgrade preserved a scoped identity, a queued request,
  a held lease and historical latency stats. The exact PyPI 0.7.0 requester
  and worker completed an echo submitted before the upgrade and another
  submitted after it, preserving both task origins. The deploy probe passed,
  and live R2 rejected an incorrect signed `Content-Length` and returned the
  exact bytes for a correct upload.
- With both Worker versions, the installed 0.7.1 CLI selected named profiles,
  reported all three queue states with pollers and truncation, drained two
  inbox topics into durable local storage, streamed NDJSON, and stopped
  through `tl inbox stop`. The 0.7.1 Worker accepted the new file-backed token
  on one reload and retry by a running client after a real 401. The first
  post-upgrade rotation check hit the documented 60-second Worker token
  cache. The repeat waited for expiry and confirmed one reload. Test queues
  were cleared and temporary identities revoked.

| Candidate artifact | SHA-256 |
| --- | --- |
| Wheel | `3b110e3a855e5b370378acdb973da527b5cd406665ef55961fc0ab611ec5c664` |
| Source distribution | `224b4a97ad873e702136e1646cf9fcf2e406906fdfe922a6a23895aea2187d30` |
| Native acceptance ZIP | `f755a8ce55ee8cc6a56e303d06ac9551eb29a933aff5425b66479c7041cb0ab1` |

## 0.7.1 publication (2026-11-22)

- The annotated tag `v0.7.1` points to
  `8e352c85d893842686be3fc7a4d9184b7665774c`. The commits differed only in
  release documentation after the candidate was built.
- The [build-only rehearsal](https://github.com/provos/tasklease/actions/runs/45119392864)
  and [PyPI publishing run](https://github.com/provos/tasklease/actions/runs/45119893385)
  passed. Both matched the qualified distribution contents after normalizing
  generated Worker paths and the bundle timestamp. Each wheel passed its
  own `RECORD` integrity check.
- Both [PyPI downloads](https://pypi.org/project/tasklease/0.7.1/) matched the
  publishing run byte for byte. PyPI's provenance records identified
  `provos/tasklease`, `workflow.yml` and the expected SHA-256 digests.
- Fresh PyPI installs on macOS, Linux and Windows each matched the downloaded
  wheel and passed the CLI version and help, dashboard and bundled Worker
  checks with Node absent. The fresh PyPI installation redeployed to the
  dedicated acceptance Worker and passed the live version, task and R2 probe.
- The [GitHub Release](https://github.com/provos/tasklease/releases/tag/v0.7.1)
  uses the changelog entry. Its downloaded wheel and sdist matched the
  verified PyPI files and the attached `SHA256SUMS`.

| Published distribution | SHA-256 |
| --- | --- |
| `tasklease-0.7.1-py3-none-any.whl` | `8ef92d2e4c7fecc5a275a1734d4db1d496ca1d4aa12315beac14bcfc666b1636` |
| `tasklease-0.7.1.tar.gz` | `67b70279bcd9b19a81664664a599a42df98cd81775c871e78154fbc83658d946` |

## 0.8.0 candidate acceptance (2026-12-08)

Candidate `5b6d3a6164d0bee3ee6add26b0c3539bbc843d61` was built from a clean
checkout after [PR #30](https://github.com/provos/tasklease/pull/30).

- The initial candidate failed the npm audit. The release branch updates the
  locked `cross-spawn`, `minimatch`, and `ws` versions. The locked install and
  dependency policy verified 301 registry versions with zero npm audit
  findings. Both distributions passed metadata, license, dashboard, Worker,
  and wheel `RECORD` checks.
- `make check` and `make build` passed on the final candidate. The Worker
  passed 253 tests, the monitor passed 58, and Python and tooling passed
  1,354 with three platform skips. Conformance passed 530 with 45 expected
  backend and platform skips.
- Installed-wheel tests without Node passed on macOS and Linux (1,237 passed,
  three Windows-only skips each) and Windows (1,222 passed, 18 platform skips).
  The first Windows run found that the retention state-machine test's temporary
  path exceeded the Windows limit when saving a duplicate reply. The fixture
  uses shorter per-history paths and the rebuilt candidate passed the rerun,
  including Windows file sharing and both Task Scheduler parsers.
- The isolated Cloudflare Worker upgraded from 0.7.1 and preserved the scoped
  credential, queued work, held lease, and hourly stats. The published 0.7.1
  client processed the queued request and saved its reply against 0.8.0. The
  new client returned the expected `identity.update` upgrade diagnostic
  against 0.7.1 and kept the same token usable after an identity update on
  0.8.0. Real R2 rejected the wrong signed content length and returned the
  exact bytes from the valid upload. Test tasks and the temporary identity
  were removed. The final candidate's runtime bytes match the wheel used for
  the isolated deployment. The rebuild changed the generated Worker README
  timestamp, the source map's `sourceRoot`, and the wheel's `RECORD`.

| Candidate artifact | SHA-256 |
| --- | --- |
| Wheel | `db42c4cf0a07f6e30aa03793ab3b9457de46d13efab36265dd21e2d9a67655f2` |
| Source distribution | `10da29ce875d92f0376c87229e98246ea8ab76405977563f1ad72156b923456f` |
| Native acceptance ZIP | `082f447a710d1b958c822586c2c894e3da15c34825dc1fe463068f2cfb1d771b` |
