# tasklease specification

Draft 5, 2026-11-15. Origin correlation, first-stage cancellation and keyed
Create retries require 0.5.0.

## 1. Purpose

Agents and workers on different machines need to hand work to each other and
get results back. Examples: an agent on macOS asks for a verification run on
Linux, a packaging agent asks for a Windows build, a developer agent asks an
adviser agent a question.

tasklease is a task board for this. It knows nothing about verification,
builds or advice. Those are *profiles*: conventions for topic names and for
the JSON a task carries, defined by each user of the service. FluxShot
Editor's profiles are in its own repository:
[tasklease-profiles.md](https://github.com/provos/fluxshoteditor/blob/master/docs/point-designs/tasklease-profiles.md).

Goals:

- One small set of atomic operations that covers request, work, reply and
  hand-off.
- Workers pull work. The service never calls a worker, and nothing has to
  reach a worker machine from outside.
- The service carries each Create's stable `origin_id` through Own and Consume.
  Rotating task IDs fence workers; origins correlate requests and their results.
  Application conversation and business identifiers remain opaque task data.

Non-goals: push notifications to workers, cancelling an entire downstream
workflow, workflow definitions, scheduling, or undoing external side effects.

## 2. Concepts

**Domain.** Every task belongs to one domain: a separate namespace for
topics, tasks, pollers and blobs. A domain name is lowercase segments of
`[a-z0-9._-]+` joined by `/`, at most 256 characters. The complete names `.`
and `..` are prohibited. The service gives the
name no meaning. A project on GitHub can use its repository
(`github.com/provos/fluxshoteditor`); a team or a home lab can use
`render-farm.example` or `acme/pipeline`. No operation reads or writes across
two domains. Every operation names exactly one domain, except the identity
operations (§4.13, §4.14), which name none. Identities are granted domains
(§3), and each domain has its own Durable Object (§7.1), which holds all of
that domain's state.

**Topic.** A path-like name: segments of `[a-z0-9._-]+` joined by `/`, at
most 128 characters, not counting a final `/error` segment. The error topic
of `t` is `t/error`, except that a topic already ending in `/error` is its
own error topic. So every valid topic has a valid error topic (§6.1), and
error topics never nest. Examples: `verify/linux`, `verified/mac-a1b2`. A topic
exists while it holds tasks or has recent pollers. Well-known topics declared
by an operator (§4.12) are always listed, even when empty.

**Task.** A record whose contents never change. `domain`, `topic`, `data`,
`creator`, `origin_id`, `created_at`, `owner`, `owned_at` and `owned_count` are fixed for as long as
an ID lives. A change of owner retires the ID and posts a copy (Own). The
only field that changes in place is `lease_until`, and only the current owner
can change it (Renew).

| Field | Type | Set by |
|---|---|---|
| `id` | string, unique forever (`t_` + ULID) | server |
| `origin_id` | TaskId of the original Create | server at Create; preserved by Own and Consume |
| `domain` | domain name | Create / Consume |
| `topic` | topic name | Create / Consume |
| `created_at` | timestamp | server at Create / Consume; copied by Own |
| `lease_until` | timestamp | server: Create, Own, Renew |
| `owned_count` | integer | 0 at Create / Consume; Own adds 1 |
| `creator` | identity name | server at Create / Consume; copied by Own |
| `owner` | `{identity, worker}` of the last Own, or null | server: Own |
| `owned_at` | timestamp of the last Own, or null | server: Own |
| `data` | JSON object, at most 256 KiB serialized | caller |

**Time.** Every timestamp, on the wire and in storage, is an integer number
of milliseconds since the Unix epoch (UTC). Durations in requests are whole
seconds and say so in their names (`hold_seconds`).

**IDs.** An ID is `t_` followed by a ULID: a millisecond time prefix and 80
random bits. IDs only need to be unique. Nothing depends on their order: the
time prefix is there to make logs easier to read. Where the service orders
tasks, it orders by `created_at` and breaks ties by ID, which gives the same
order every time but no meaningful order among tasks created in the same
millisecond. That includes the tasks one Consume posts to the same topic.

**Lease.** A task is *available* when `lease_until <= now` and *held*
otherwise. "Now" is always the server's clock. Create posts a task with
`lease_until = now − 5 s`, so a new task is available immediately.

**ID rotation.** Own retires the task's ID and posts a copy under a new ID.
Consume retires the ID and may post successors with fresh IDs. Delete and
Cancel retire it without successors. Renew keeps the ID. IDs are
never reused. So the ID a worker holds works as a fencing token: once a lease
expires and another caller owns the task, the old ID is gone, and every
Renew, Consume or Delete with it fails with `not_found`. Only Own changes who
holds a task, so only Own needs a new ID.

**Lineage.** A task's lineage is the chain from its Create (or the Consume
that posted it), through any Owns, to the Consume or Delete that ends it. A
lineage ends at most once.

**Origin.** Create sets `origin_id = id`; callers cannot supply it. Own and
Renew preserve it. Consume copies the consumed task's origin onto every
successor, including error tasks and operator moves. Only a holder (or an
operator) can produce descendants of an existing origin. Creating a separate
task, even with another request's ID in its data, always produces a different
origin. Fan-out descendants share an origin and have distinct fencing IDs.

**Initial task.** An internal `root` flag is set by Create, preserved by Own,
and cleared on every Consume successor. At most one live initial task exists
for an origin. Cancel targets only that task, including while held or lapsed;
it never follows the origin into successor tasks.

## 3. Identity and authorization

**Credentials.** Each machine, or each agent host, gets one bearer token at
provisioning. Bearer tokens are the only access control in version 1; there
is no Cloudflare Access or other gateway in front of the API. The service
stores only the token's SHA-256, in an identity record. An identity has at
most 256 domains, and each scope list at most 256 globs:

```json
{
  "name": "linux-1",
  "domains": ["github.com/provos/fluxshoteditor"],
  "scopes": {
    "create": ["verified/*", "built/*", "advised/*",
               "verify/linux/error", "build/linux/error"],
    "own":    ["verify/linux", "build/linux"],
    "read":   ["**"]
  },
  "operator": false
}
```

Identity Add returns `invalid`, before storing an identity, if an automatic
error grant (§4.13) would exceed the 256-character glob limit or a scope
list's 256-entry limit.

**Worker label.** Several workers can share one machine and one identity.
Each request carries an `X-Worker` header (for example `verify-a`): 1 to 256
characters of `[A-Za-z0-9._-]`. The label is self-reported and not
authenticated. It is recorded as part of `owner` and
of the poller list, and is used for diagnosis only.

**Scopes.** A scope is a list of topic globs. A glob is matched against the
whole topic name, segment by segment:

- A literal segment matches only itself.
- `*` inside a segment matches any run of characters within that segment,
  including none: `mac-*` matches `mac-a1b2` and `mac-`. A segment that is
  only `*` matches exactly one whole segment.
- `**` must be a whole segment. It matches one or more whole segments, never
  zero.

So `verify/*` matches `verify/linux` but not `verify` or
`verify/linux/error`; `verify/**` matches both `verify/linux` and
`verify/linux/error` but not `verify`. A glob for a topic and its error
topic is therefore two globs: `verify/linux` and `verify/linux/error`.

A glob is 1 to 256 characters: segments of `[a-z0-9._-]` and `*`, separated
by `/`, with `**` only as a whole segment. A topic is at most 134 characters,
so the limit leaves room for any useful glob.

| Operation | Needs |
|---|---|
| Create | `create` on the topic |
| Own | `own` on every requested topic |
| Renew | `own` on the topic |
| Consume | `own` on the task's topic and `create` on every new task's topic |
| Read, Tasks List, Topic Pollers | `read` or `own` on the topic |
| Topics List | `read` (filtered to the topics that `read` matches) |
| Delete | see the holder rule |
| Cancel | original task creator or operator; domain membership required, no topic scope required |
| Blob put URL | a non-empty `create` list on the domain |
| Blob get URL | a non-empty `read` or `own` list on the domain |
| Topic Declare | operator on the domain |
| Identity Add / Revoke / Rotate / List | the admin token (§7.1), not an identity |
| Identity Whoami | any identity token |
| Monitor Snapshot | `read` or `own` (filtered to the topics they match) |

Blobs are scoped to a domain, not to topics: anyone who can read in a domain can
read its blobs.

**Trust model.** The service authenticates every caller, and the scopes are
the trust boundary. An identity with `create` on a topic is trusted to post
anything to that topic, and an identity with `own` on a topic is trusted to
answer what it takes from there. Clients do not check further who sent a
task. Anyone who needs tighter trust grants narrower scopes.

**Holder rule.**

- Renew and Consume need the caller's identity to equal `owner.identity`.
- Delete is allowed for the owner, or for the creator when the task has never
  been owned (`owner` is null).
- An operator identity may do anything in its domains.

Delete keeps its exact-ID fence and holder rule. Separately, Cancel lets the
creator end its initial task by origin before the first Consume, even after
Own rotates the task ID. Workers observe removal through Renew or Consume;
handlers can cooperate with lease revocation to stop local work.

## 4. Operations

Transport: `POST https://<host>/v1/<operation>` with a JSON body, an
`Authorization: Bearer <token>` header and an `X-Worker: <label>` header.
Identity Add, Revoke, Rotate and List (§4.13) take the admin token in place
of an identity token, and ignore `X-Worker`. One request needs no token:
`GET /v1/version` returns `{service_version, protocol}`, so a client can
check that it matches the service before it has credentials. This section is the whole wire protocol.

Success is `200 {"ok": true, ...}`. Failure is
`{"ok": false, "error": {"code": "...", "message": "..."}}` with this status:

| Code | HTTP | Meaning |
|---|---|---|
| `invalid` | 400 | malformed request, bad topic name, bad duration, a name or list over its limit |
| `unauthenticated` | 401 | missing or unknown token |
| `forbidden` | 403 | scope, holder rule, or conditional Delete refused it |
| `not_found` | 404 | no task with this domain, topic and ID |
| `empty` | 404 | Own found no available task, or its wait ended |
| `exists` | 409 | Identity Add for a name already in use |
| `too_large` | 413 | `data` over 256 KiB, more than 16 new tasks, or a blob over 2 GiB |

A refused operation changes no task or keyed-submission state. An empty Own
may still record poller activity (§4.9). For all other refusals, every check
runs before the transaction writes anything.

### 4.1 Create

`create {domain, topic, data, idempotency_key?}` → `{id}`

Posts a task with `lease_until = now − 5 s`, `owned_count = 0`,
`owner = null`, `creator` = the caller, and `origin_id = id`. It is marked as
the initial task internally.

An optional `idempotency_key` is a canonical lowercase, hyphenated UUIDv7.
Generate one fresh key per logical submission and reuse it for retries.
The key is scoped to `(domain, creator identity name, key)`. The first accepted
request wins: for seven days from that acceptance, valid and authorized replays
return the original `id` without creating work, changing the original task,
incrementing creation statistics, extending retention, or waking Own waiters.
Replays ignore changes to topic or payload after normal validation and scope
checks. There is no content-conflict error. Token rotation preserves this
namespace; different creators and domains have independent namespaces.

The mapping survives Own, Consume, Delete and Cancel, so replay returns the
original origin even after the task's fencing ID rotates or the task is gone.
Retention uses service acceptance time, never the UUID's timestamp. At exactly
seven days the mapping is still live; after that it may create another task.
Omitting a key creates independent work on every call. This controls duplicate
creation; worker lease expiry can still cause repeated execution.

### 4.2 Own

`own {domain, topic, hold_seconds, wait_seconds?}` → `{task}`

`own {domain, topics: [topic, ...], hold_seconds, wait_seconds?}` → `{task}`

Supply exactly one of `topic` and `topics`. The list contains 1–16 distinct
literal topic names in the same domain. Invalid selectors return `invalid`.
The caller needs `own` on every selected topic before any poll is recorded.
One claim transaction selects the available task with the smallest
`(created_at, id)` across the selected topics, regardless of list order.
The returned task carries its actual topic for Renew, Consume and Delete.
Later arrivals cannot overtake an older available task with an earlier
creation timestamp. An expired lease retains its original creation time.

Atomically, it retires the task and posts a copy with a new ID,
`lease_until = now + hold_seconds`, `owned_count + 1` and
`owner = {caller, worker label}`. It returns the whole new task, data
included.

`hold_seconds` is between 1 and 86400.

`wait_seconds`, when present, is between 0 and 30 and defaults to 0. With 0,
Own answers at once. With a positive value and no available task, Own holds
the request until a task becomes available in any selected topic or the wait ends,
then returns the task or `empty`. A task becomes available when a Create or
Consume posts it, or when a held task's lease expires. The caller's scopes and
the domain are checked before the wait begins and are not rechecked.

The wait is a hint to wake early, never a reservation: concurrent waiters
race, and each Own transaction checks the entire selection again. Fencing is unchanged.
Avoiding a claim for a client that has gone is best effort. A client that
closes its connection during the wait normally cancels it before any claim.
After a silent network drop (no close reaches the service, as with a
sleeping laptop) the service may still claim a task for the request; that
task stays held, unseen, until its `hold_seconds` lease expires, as with any
lost Own response.

A held request is never a guarantee of a later answer from the same waiter.
When the wait cannot be held, Own answers `empty` with `"wait_refused": true`
in the error object: when any selected topic already holds the maximum number of
waiters, or the caller's identity its maximum within any selected topic (Own still
attempts the claim first), when a deployment or a reset Durable Object
ends a wait before any claim, or when a wait loses the bounded number of
claim races it is allowed before its deadline. A failure during a claim stays
an ambiguous `500`. `wait_refused` appears only on such answers, so a client
can back off instead of treating the answer as a completed wait and polling
again straight away.

Every Own, including one that returns `empty` or waits, updates the caller's
entry in each selected topic’s poller list (§4.9). A held request counts
once toward each selected topic’s waiter limits and releases every slot
when the wait ends. Only the claimed topic records ownership activity.

### 4.3 Renew

`renew {domain, topic, id, hold_seconds}` → `{task}`

Sets `lease_until = now + hold_seconds` on the live task `id` and returns the
task. The ID and every other field stay the same, so retrying a Renew whose
reply was lost is harmless. A task whose lease has run out can still be
renewed, as long as no one has owned it since, because its ID is still live.

Errors: `not_found` (another caller owned it, or it was consumed or deleted),
`forbidden` (the caller is not the owner).

### 4.4 Read

`read {domain, topic, id}` → `{task}`

Returns the whole task. It takes no lease and changes nothing. Error:
`not_found`.

### 4.5 Delete

`delete {domain, topic, id, lease_before?}` → `{}`

Retires the task with no successor, under the holder rule (§3). Errors:
`not_found`, `forbidden`.

If `lease_before` is supplied (a timestamp), the stored lease must be strictly
older than it; otherwise Delete returns `forbidden` without changing anything.
The holder and cutoff checks share the deletion transaction. `tl prune` uses
this guard so a concurrent Renew cannot turn an abandoned task into live work
between listing and deletion and still have it deleted.

### 4.6 Consume

`consume {domain, topic, id, tasks: [{topic, data}, ...]}` → `{ids: [...]}`

Atomically, it retires `id` and posts each new task as Create would, in the
same domain. Up to 16 new tasks. An empty array ends the lineage with no
follow-up, which is a Delete that respects the fence. The returned `ids` are
in the order of `tasks`. Each successor inherits the source's `origin_id`
and is no longer an initial task, including when posted to the same topic.

Errors: `not_found`, `forbidden` (not the owner, or no `create` scope on a
target topic), `too_large`.

### 4.7 Topics List

`topics.list {domain, glob?}` → `[{topic, available, held, oldest_available_at, declared, active_waiters}]`

Lists the topics in one domain that hold tasks, have pollers active or renewed
in the last 7 days, or are declared (§4.12). Results are filtered by the
caller's `read` scope. `domain` is required, so the call goes to exactly one
Durable Object. To cover several domains, a client calls it once per domain
from `identity.whoami` (§4.14).

`active_waiters` is the count of long-poll Own calls currently parked on the
topic in the Durable Object's memory (nonnegative integer). It counts parked
requests rather than unique `(identity, worker)` pairs, so it can exceed the
number of `active: true` pollers when one worker runs multiple concurrent long
polls, and a multi-topic Own increments `active_waiters` on each topic it waits
on. See §4.9 for the transient caveats shared with `Poller.active`.

### 4.8 Tasks List

`tasks.list {domain, topic, cursor?}` → `{tasks: [{id, origin_id, state, created_at, lease_until, owned_count, owner, owned_at, creator}], cursor?}`

Never returns `data`. `state` is `available` or `held`. Pages hold up to 500
tasks, ordered by `(created_at, id)`.

**Cursor.** `cursor` is an opaque string. The server builds it from the last
task on the page, as base64url of `v1:<created_at>:<id>`, and the next page
returns the tasks that sort after that pair. A response without `cursor` is
the last page. A malformed cursor is `invalid`.

Paging is a best-effort view of a topic that keeps changing. Because Own
copies `created_at`, a task that is owned while a client is paging keeps its
place in the order, even though its ID changes. So a task is never skipped
or repeated, unless its `created_at` equals the cursor's own `created_at` to
the millisecond: then its new ID may sort before or after the cursor. A task
consumed or deleted between pages just disappears. A task created between
pages shows up on a later page.

### 4.9 Topic Pollers

`topic.pollers {domain, topic}` → `[{identity, worker, last_polled_at, last_owned_at, last_renewed_at, active}]`

One entry per (identity, worker label) that has called Own or renewed its own
task on the topic in the last 7 days. This answers "is anyone serving
`verify/windows`?" without a registration step. A worker that waits for local
capacity before polling (§6.1) only polls while it is able to take work.
`tl request` uses it to warn when no worker is serving the topic.
`last_polled_at` is accurate to about a minute: an empty Own refreshes it only
once it is a minute old, so idle polls usually write nothing. A long wait
records its start time, so a waiting worker remains listed. `last_owned_at` is
exact.

`last_renewed_at` is exact (or `null` if never renewed): whenever a task's
owning identity calls Renew, the service updates `last_renewed_at` for the
task's recorded `(topic, owner.identity, owner.worker)` without modifying
`last_polled_at` or `last_owned_at`. An operator renewing another identity's
task or an unowned task does not write to `pollers`. Poller rows and their
topic presence are retained for 7 days from the newer of `last_polled_at` and
`last_renewed_at`.

`active` is `true` iff at least one long-poll Own call for that
`(identity, worker)` is currently parked on the topic in the Durable Object's
memory. `active` and `active_waiters` are positive-only live signals with
specific caveats:

- A worker paused waiting for local `Capacity` (§6.1) does not call Own and
  always reports `active: false` even while healthy.
- `active` can briefly flicker `false` during the short gap between consecutive
  long-poll requests or during a claim retry.
- An abruptly disconnected client's parked waiter can remain `active: true` for
  up to 30 seconds until its wait expires; conversely, a Durable Object
  eviction drops all in-memory waiters immediately (`active: false`,
  `active_waiters: 0`) until clients reconnect.
- `active_waiters` counts parked requests (not unique workers) and counts a
  multi-topic Own on every topic it waits on.

### 4.10 Blob Put URL

`blob.put_url {domain, name, size, sha256}` → `{key, url, expires_at}`

The server builds the key as `<D>/<yyyy-mm-dd>/<ULID>/<name>`, where `<D>`
is the domain name with each `/` written as `%2F`, so the domain is always
exactly one key segment. These percent signs are literal bytes in the R2 key
and are encoded again when constructing its S3 URL. Without that encoding,
domain `acme`'s prefix
`acme/` would also be the start of every key in domain `acme/pipeline`. The
caller never supplies a key, so it cannot write outside its domain. `url` is a
presigned R2 PUT, valid for 1 hour, with `size` signed as its
`Content-Length`. The uploader puts `sha256` into the task data next to the
key, and readers check it after download.

- `name` must match `[A-Za-z0-9._-]{1,128}` and not be `.` or `..`: one
  segment, no `/`.
- `size` is between 1 byte and 2 GiB. `sha256` is 64 hex characters.

Errors: `invalid`, `forbidden`, `too_large`.

### 4.11 Blob Get URL

`blob.get_url {domain, key}` → `{url, expires_at}`

Before it signs anything, the server checks that the key's first segment
equals the caller's encoded domain `<D>`, and that the rest has the shape
`blob.put_url` builds. A caller scoped to one domain
cannot sign a URL for another domain's key. `url` is a presigned R2 GET, valid
for 1 hour.

Errors: `invalid` (wrong prefix or shape), `forbidden`, `not_found` (no such
object).

### 4.12 Topic Declare

`topic.declare {domain, topic, declared: true|false}` → `{}`

Adds the topic to, or removes it from, the list Topics List always shows.
Declaring a topic grants nothing; scopes do that. Declarations are stored in
the domain's own Durable Object, next to its tasks and pollers (§7.2).

Errors: `invalid`, `forbidden`.

### 4.13 Identity Add, Update, Revoke, Rotate, List

These operations need the admin token.

`identity.add {name, domains, scopes: {create, own, read}, operator}` → `{name, token}`

Creates an identity and returns its token. This is the only time the token
is shown, and the server keeps only its SHA-256. `name` matches
`[a-z0-9-]{1,64}`. For every glob in `own`, the server adds `<glob>/error` to
`create`, so a worker can always move a broken task out of the way (§6.1).
This is an append-only expansion of each glob as written. Manually owning
an error topic does not also grant `create` on that topic; a manual Consume
into it needs an explicit create grant.

`identity.update {name, domains?, scopes?, operator?}` → `{identity}`

Updates an existing identity in place without changing its token hash,
`created_at`, or `last_seen_at`, and returns the updated `IdentitySummary`
(including post-expansion scopes). At least one mutable field (`domains`,
`scopes`, or `operator`) must be supplied. `domains: []` is valid and
quarantines the identity from all domains without revoking its token. When
`scopes` is provided, it must be a complete `{create, own, read}` object and
atomically replaces the stored scopes using the same `<glob>/error` expansion
and 256-entry / 256-character limits as `identity.add`, preventing orphaned
`<old-own>/error` grants.

The handling Worker isolate evicts the updated identity from its local token
cache immediately; globally, permission changes propagate within:

- up to **60 seconds** across Worker isolates (token cache TTL, §7.1);
- up to **90 seconds** worst-case for revoking `own` (60-second token cache
  plus a 30-second already-parked long poll);
- up to **5–6 minutes** for `tl monitor`'s cached domain list (`whoami`
  refresh every 300 seconds plus the 60-second token cache).

`identity.revoke {name}` → `{}`. Evicts the identity from the handling isolate
at once and stops the token globally within 60 seconds: other Worker isolates
keep token lookups in memory for up to that long (§7.1). Tasks the identity
owns keep their leases and come back when those expire.

`identity.rotate {name}` → `{token}`. Issues a new token and revokes the old
one, on the same 60-second terms.

`identity.list {}` → `[{name, domains, scopes, operator, created_at, last_seen_at}]`.
Never returns tokens or hashes. `last_seen_at` is accurate to about two
minutes (§7.1).

Errors: `invalid`, `unauthenticated`, `exists`, `not_found`.

### 4.14 Identity Whoami

`identity.whoami {}` → `{name, domains, scopes, operator}`

Called with an identity token (not the admin token), it returns the caller's
own identity record. The CLI uses it to loop over the caller's domains, and
to report a missing scope before an operation fails with `forbidden`.

Errors: `unauthenticated`.

### 4.15 Monitor Snapshot

`monitor.snapshot {domain, hours?}` → `{domain, generated_at, topics: [...], stats: [...]}`

Everything a dashboard needs about one domain, in one call to one Durable
Object. Only topics the caller may `read` or `own` are included.

- `topics`: for each topic, what Topics List returns for it, plus its
  pollers (as Topic Pollers) and the summaries of its first 100 tasks (as
  Tasks List, no `data`), with `truncated: true` when there are more.
- `stats`: the hourly statistics (below) for the last `hours` hours
  (default 24, at most 720), one row per topic and hour that had activity.
  This includes the current hourly bucket and the preceding `hours - 1`
  buckets. Authorized historical topics remain in statistics even when they
  no longer have tasks, recent pollers or a declaration.

Errors: `invalid`, `forbidden`.

**Hourly statistics.** Each domain keeps one row per topic per hour, the
hour being the timestamp rounded down to a multiple of 3,600,000. The rows
are updated inside the same transactions as the operations they count, so
they are exact, and kept for 30 days.

| Field | Counts |
|---|---|
| `created` | tasks posted to the topic, by Create or by a Consume |
| `owned` | successful Owns |
| `reowned` | Owns of a task that had been owned before (`owned_count` ≥ 1): a lease ran out |
| `consumed`, `deleted` | lineages ended in the topic, by Consume or by Delete/Cancel |
| `wait_ms_sum`, `wait_ms_max`, `wait_count` | for each first Own: `now − created_at`, how long a task waited for a worker |
| `run_ms_sum`, `run_ms_max`, `run_count` | for each Consume of an owned task: `now − owned_at`, elapsed time since the latest claim |
| `completion_latency` (optional) | for each Consume of a task with a known first claim: `wait_ms_sum` adds posting to first claim, `after_claim_ms_sum` adds first claim to Consume, and `count` counts the same tasks for both |

Averages are `sum / count`. The service keeps no percentiles.
Both `completion_latency` measurements belong to the Consume hour. Their
averages add to mean time from posting to Consume for the measured tasks.
Time after first claim includes any reclaims and intervening waits. The
field is absent when an hour has no paired observations, including historical
hours recorded before the field was introduced.

### 4.16 Cancel

`cancel {domain, topic, origin_id}` → `{}`

Retires the initial task matching `(topic, origin_id)`, whether available,
held, or lease-lapsed. Domain membership is required; no topic scope is
required. The caller must be the task's creator or an operator. The lookup,
authorization, deletion and `deleted` statistic share one transaction.

If Cancel wins before Consume, subsequent Renew and Consume of the removed
task return `not_found` and post no successors. If Consume wins first, Cancel
returns `not_found` and leaves successors intact, even on the original topic.
Cancellation does not undo handler side effects or force an immediate local
process stop.

Errors: `not_found` (wrong topic, unknown origin, removed initial task, or
first Consume already completed), `forbidden` (another creator, or outside
the caller's domains).

## 5. Delivery semantics

**A result is delivered once, but work may run twice.** Each lineage ends at
most once, because only the live ID can end it and only one caller holds the
live ID. Work runs more than once when a lease expires while the worker is
still busy or after it has crashed. The next owner starts again, and the
first worker's Renew or Consume fails with `not_found`.

**A lost reply, by operation:**

| Operation | What the caller sees | Effect |
|---|---|---|
| Own | timeout; never learns the new ID | the copy stays held until its lease expires, then becomes available with `owned_count` raised |
| Renew | timeout | retry with the same ID; Renew is idempotent |
| Consume | timeout; a retry returns `not_found` | the task was consumed, cancelled, deleted, or re-owned; the stale ID cannot post successors. `not_found` alone does not prove a reply was delivered |
| Delete | timeout; a retry returns `not_found` | the task is gone either way |
| Cancel | timeout; a retry returns `not_found` | the initial task is gone, but it may have been consumed before Cancel; successors are left alone |
| Create | timeout; acceptance is uncertain | reuse the original UUIDv7 `idempotency_key` within seven days to recover its origin; without a key, a retry may create a second task |

**Lease deadline on the client.** A client works out its deadline as the
local monotonic time when it *sent* the Own or Renew, plus `hold_seconds`.
That deadline is always a little early compared with the server's, so
decisions based on it are safe.

**A timeout is not `not_found`.** A network error, a timeout or a 5xx says
nothing about who holds the task. A worker keeps retrying Renew and Consume
until its local lease deadline passes. Only `not_found` (or `forbidden`)
means the task is no longer its own, and only then does it stop working on
it.

**`owned_count`** counts how many times the task has been owned. The service
attaches no policy to it. A worker that sees a count above its limit (for
example 3) should Consume the task into the reply topic with an error, rather
than run it again.

## 6. Usage patterns

### 6.1 Worker loop

Automated workers operate only on non-error work topics. Both the worker
library and `tl worker` refuse topics ending in `/error` before calling Own.
Error topics are handled manually by operators. A non-operator manually
owning an error topic needs an explicit `create` grant to Consume into that
same topic; the automatic glob expansion in §4.13 does not grant it.

```text
LEASE = 600 s; RENEW_EVERY = 180 s; MAX_OWNED = 3
while not stopping:
    wait for local capacity                        # before Own, never after
    task = own(domain, selected_topics, LEASE)
    if empty: release capacity; sleep(poll interval − time Own held); continue
    if stopping:                                   # stop arrived during the Own
        renew(task.id, 1 s), ignoring any failure  # hand it back unrun
        release capacity; exit
    start renewer(task.id):
        every RENEW_EVERY: renew(task.id, LEASE)
            network error, timeout, 5xx: retry until the local lease deadline
            not_found or forbidden, or the deadline passed: mark the task lost
    if task.owned_count > MAX_OWNED:
        finish(task, status="abandoned")
    elif (request := validate(task.data)) is invalid:
        finish(task, status="rejected")
    else:
        result = do the work                       # stop early if the task is lost
        finish(task, result)
    stop renewer; release capacity

finish(task, outcome):
    if the task is lost: return                    # someone else owns it now
    if the work succeeded:
        successors = reply(task, outcome)          # 0-16 new tasks: a reply,
        r = consume(task.id, successors)           # or a pipeline's next stages
        if r is ok or r is not_found: return
    elif task.data has a well-formed reply topic:
        r = consume(task.id, [{topic: reply_topic, data: failure(task, outcome)}])
        if r is ok or r is not_found: return
    # no reply topic for a failure, or forbidden, invalid or too_large
    r2 = consume(task.id, [{topic: error_topic(task.topic),
                            data: {original: task.data, outcome: outcome, error: r}}])
    if r2 is too_large:
        consume(task.id, [{topic: error_topic(task.topic),
                           data: bounded(task.data, outcome, r)}])
```

Because Renew keeps the ID, the renewer and the main loop share one ID that
never changes; access to that ID needs no mutex. The local deadline and lost
state still need synchronization. A deadline watchdog marks the task lost
even while a network call is blocked, and a late Renew response cannot revive
a locally lost task.

`reply_topic` is not part of the protocol: the service treats task data as
opaque JSON. It is an optional field of the data that requesters using the
supplied tooling set (§6.2). A successful handler decides what comes next: a
request/reply handler returns one task for the request's reply topic, and a
pipeline stage returns the next stages' tasks, which need no reply topic. A failure (a rejection, an
exception, too many Owns) goes to the task's reply topic when it has one, so
the requester learns of it, and otherwise to the error topic.

**Every task ends.** Whatever is wrong with a task (data that does not parse,
a reply topic the worker may not write to, a reply that comes out too large),
`finish` puts it in the topic's error topic (`<topic>/error`, §2), where
the operator sees it. A task that
keeps failing never sits in the work topic forever. The error topic's data
wraps the original data and the outcome, so it can go over the limit. A
worker that gets `too_large` there sends the bounded form instead:
`{original, outcome, error, truncated: true}`, where `original` and
`outcome` are the start of each one's JSON text, as strings, cut so that the
whole payload serializes to at most 128 KiB. The cut is measured on the
serialized payload, not on the strings, because escaping in JSON can make a
string several times longer. So the bounded form always fits, whatever the
task or the outcome held. For each non-error work topic an identity can
`own`, the glob expansion in §4.13 grants `create` on `<topic>/error`, so
this automated worker's last Consume is always allowed.

**Replies stay small.** A reply echoes the request's identifying fields only,
never the whole request data. A request near the size limit would otherwise
make every reply to it `too_large`.

**Capacity first.** A worker claims its local slot (a machine lock, a GPU, a
build lane) *before* calling Own. A worker that owns a task and then waits
for a slot holds the task back from other machines.

### 6.2 Requester

1. Pick a reply topic that no other requester drains, such as
   `verified/<agent-id>`.
2. Create the request, with `reply_topic` in its data. The returned `id` is
   the new `origin_id`; save the local request record under that origin.
3. A worker consumes the request and posts the reply. The server carries
   the origin through the handoff, independently of the reply data or worker
   identity. The requester durably saves replies before deleting them.
4. Cancel the initial request by origin while it is queued, held, or lapsed.
   Once Consume posts successors, first-stage cancellation is no longer
   available. Broader workflow cancellation belongs to the application.

### 6.3 Agent CLI

`tl` is one binary for agents, workers and operators. Agents use it as a
blocking command, and the harness runs it in the background and notifies the
agent when it exits:

```bash
tl request --domain github.com/provos/fluxshoteditor --topic verify/linux \
  --reply-topic verified/mac-a1b2 --data @request.json --wait --timeout 6h
```

It prints `origin_id`, the reply's `data`, and `creator` as JSON. Exit codes:
0 reply delivered, 3 timed out (the pending request remains saved), 1 service
or local-state error.

- `tl request` requires `--topic`, `--reply-topic`, and `--data`. It
  makes one Create attempt. Optional `--idempotency-key UUIDV7` recovers the
  same origin across retries within seven days. Without a key, each call creates
  independent work; caller-supplied request IDs and resend are removed.
- `tl wait --origin-id …` resumes a saved request, checking local replies first.
- `tl cancel --origin-id …` uses the saved request's domain and initial topic.
- `tl cancel --origin-id … --topic … [--domain …]` cancels directly without
  requiring an agent ID or local Store. `--domain` alone is invalid in store mode.
- `tl inbox` lists every saved reply, including messages with no local request.

**File names.** Agent directories use `h(agent_id)`, the first 32 lowercase
hex characters of SHA-256 over the UTF-8 ID, avoiding case collisions and
Windows-reserved names. Request and reply filenames use the canonical,
server-made `<origin_id>.json` directly. The fixed `t_` prefix and uppercase
ULID suffix are portable. Each agent directory holds `agent.json` metadata.

**Local request record.** `Store.submit` validates and detaches the payload,
sets `data.reply_topic`, calls Create, validates its returned ID, then publishes
`requests/h(agent)/<origin_id>.json` with
`{origin_id, domain, topic, reply_topic, created_at, data}`. Task data is opaque:
`data.request_id` is neither injected nor used for correlation.

If Create fails or its response is lost, there is no local request record.
With `Store.submit(..., idempotency_key=key)` or `tl request --idempotency-key`,
retrying with the same retained UUIDv7 recovers the original origin within seven
days. Keep the original arguments and persist the key before the first Create
for recovery across process crashes. `tasklease.names.new_idempotency_key()`
generates a fresh UUIDv7 on Python 3.12+. A new key creates independent work.

Without a key, a retry creates another origin and both submissions may execute.
An eventual
reply from an uncertain first submission is retained as an unmatched inbox
entry and cannot collide with the retry. If Create returns a known origin
but local publication fails, `SubmissionError.origin_id` and the CLI error
expose that origin so the caller can inspect it or cancel directly. A crash
before publication can still leave an unmatched submission. No sidecars or
`submission_unknown` state are used.

When a keyed replay finds an existing local request, Store validates its domain
and returns the first saved intent with its original timestamp and current reply
state. Other input changes are ignored. The service returns only the origin,
so rebuilding a missing local record requires the original request arguments.

If the request intent was saved and verified but reading its reply state
fails, `ReplyStateError(StoreError)` instead exposes the saved `origin_id`
and a diagnostic that the request was saved. The CLI adds `tl wait` recovery
guidance; library applications can present their own recovery action.

**Local reply store.** Each drain or poll:

1. Own the reply topic with a short hold (60 s); stop on empty.
2. Read `origin_id` from the server task fields and durably publish
   `replies/h(agent)/<origin_id>.json` with
   `{task_id, origin_id, topic, creator, created_at, received_at, data}`.
   A missing or invalid origin is an error and is never acknowledged.
   On an existing filename, validate and keep the saved record. Compare its
   stable content (`topic`, `creator`, `created_at`, and `data`) with the incoming
   reply, using canonical JSON bytes. Unchanged content is already durable.
   Different content is durably published to
   `replies/h(agent)/duplicates/<origin_id>-<fingerprint>.json` before Delete.
   The fingerprint is SHA-256 of that canonical content, excluding the rotating
   task ID and local receipt time. Existing archive files are validated before
   acknowledgement. Any persistence or validation failure leaves the server copy
   unacknowledged.
3. Delete the owned task using its current fencing ID.

`reply()` and `wait()` select the first reply per origin. `inbox()` also returns
archived conflicting observations with `duplicate: true`; selected replies have
`duplicate: false`. Each observation includes its creator and expires seven days
after its first local receipt. Archives do not replace an expired selected reply.
Two successor lineages with identical stable content remain indistinguishable;
the archive preserves distinct content, not a count of independent executions.
Independent Create submissions receive distinct origins, so unsolicited messages
cannot take a request's answer slot. Session conversations that answer with another Create
use application fields such as `in_reply_to` and validate sender identity.

**`publish_new(path, bytes) → created | exists`.** Every immutable data file
the CLI and worker library publish for other processes to find (replies,
request records, profile caches) goes through this one operation, never
through direct file calls. Its contract, on every platform:

- **Atomic:** a reader sees either no file or the whole file, never part of
  it.
- **Durable:** when it returns `created`, the bytes are on disk.
- **No replace:** if `path` exists, it returns `exists` and changes nothing.
  Of two processes publishing the same path at once, exactly one gets
  `created`.

The implementation differs by platform (POSIX and Windows) and lives in one
module; nothing else in the code knows the difference.

Transient worker stop markers contain no task data: their existence is the
complete signal, and the worker removes them immediately. They use exclusive
empty-file creation without a later path-based flush, which could race that
removal. Stop markers do not promise power-loss persistence. Mutable
configuration uses the explicitly replacing atomic operation in design §5.2.

The agent ID is also part of the agent's reply topic, so it must be a
valid topic segment (§2). `tl` refuses any other agent ID.

The reply is durable before Delete. If the process dies between save and
Delete, the next Own rotates the ID but preserves the origin, so the existing
file remains the answer. Independent processes need no drain lock. `wait`
checks the origin's reply path first, then drains, sleeps and repeats; it can
read a retained reply even without the original request record.

`ReplyRecord.matched` means a corresponding local request file currently
exists. It is derived at read time, not a trust decision; concurrent pruning,
cancellation or publication may change it. Request state is `pending` without
a saved reply, `answered` with one. Successful Cancel removes the request
record; `not_found` leaves it in place because a reply may be in flight.

Replies expire seven days after receipt. Pruning removes expired replies
first, then requests older than seven days with no retained selected reply. It also
removes abandoned publication temporaries older than a day. Draining prunes
at most once a day across all local agents via a root-level daily marker,
cleaning expired root prune markers and abandoned root publication temporaries
while leaving empty agent directories and `agent.json` metadata intact;
`tl inbox --prune` prunes the selected agent explicitly, and
`tl inbox --all --prune` prunes all local agents along with expired root prune
markers and abandoned root publication temporaries. The 0.5.0 store
rejects legacy or mismatched record filenames: upgrade requires resetting old
local stores in a coordinated deployment (see releasing.md).

## 7. Cloudflare implementation

### 7.1 Layout

- **Worker**: HTTP API, token check, scope check. It forwards each operation
  to the domain's Durable Object.
- **Domain Durable Object** (`idFromName(domain)`), with SQLite storage. It
  holds all of one domain's state: tasks, pollers and declared topics. Every
  operation is one `transactionSync`, and the object runs one request at a
  time, so Own, Renew and Consume are atomic with no further locking. Do not
  use KV: it is eventually consistent, so two workers could own the same task.
- **Registry Durable Object**: identities only (token hashes, domains,
  scopes), the one kind of state that spans domains. Identity operations
  (§4.13) write it. They need the admin token, which is stored as a Worker
  secret and held only by the operator. The admin token is compared directly
  and never cached. It is not an identity and cannot own, create or read
  tasks.
- **Token cache.** Every request needs its token resolved to an identity, and
  one Durable Object serves one request at a time, so the registry must not
  be asked on every call. Each Worker isolate keeps `sha256(token) → identity`
  in memory for up to 60 seconds. Successful `identity.update`,
  `identity.revoke`, and `identity.rotate` calls evict matching entries from
  the handling isolate immediately, while other isolates observe changes
  within 60 seconds (§4.13). An unknown token is not cached, so a newly added
  identity works at once.
- **`last_seen_at`.** A cache miss already calls the registry, so that same
  lookup sets the identity's `last_seen_at`, but only when the stored value
  is more than a minute old: most lookups only read, so the registry answers
  without waiting for a storage commit. No other request touches the
  registry. For an identity in active use, `last_seen_at` is accurate to
  about two minutes (the token cache's minute plus the write interval).

### 7.2 Storage

```sql
CREATE TABLE tasks (
  id TEXT PRIMARY KEY, origin_id TEXT NOT NULL DEFAULT '',
  root INTEGER NOT NULL DEFAULT 0, topic TEXT NOT NULL,
  created_at INTEGER NOT NULL, lease_until INTEGER NOT NULL,
  owned_count INTEGER NOT NULL, creator TEXT NOT NULL,
  owner_identity TEXT, owner_worker TEXT, owned_at INTEGER, first_owned_at INTEGER,
  data TEXT NOT NULL
);
CREATE INDEX tasks_pick ON tasks (topic, created_at, id, lease_until);
CREATE UNIQUE INDEX tasks_root_origin ON tasks (origin_id) WHERE root = 1;
CREATE TABLE create_keys (
  creator TEXT NOT NULL, key TEXT NOT NULL,
  origin_id TEXT NOT NULL, created_at INTEGER NOT NULL,
  PRIMARY KEY (creator, key)
);
CREATE INDEX create_keys_expiry ON create_keys (created_at);
CREATE TABLE pollers (
  topic TEXT, identity TEXT, worker TEXT,
  last_polled_at INTEGER, last_owned_at INTEGER, last_renewed_at INTEGER,
  PRIMARY KEY (topic, identity, worker)
);
CREATE INDEX pollers_expiry ON pollers (last_polled_at);
CREATE INDEX pollers_renewed ON pollers (last_renewed_at, topic)
  WHERE last_renewed_at IS NOT NULL;
CREATE TABLE declared_topics (
  topic TEXT PRIMARY KEY, declared_by TEXT NOT NULL, declared_at INTEGER NOT NULL
);
CREATE TABLE stats_hourly (
  topic TEXT, hour INTEGER,
  created INTEGER, owned INTEGER, reowned INTEGER,
  consumed INTEGER, deleted INTEGER,
  wait_ms_sum INTEGER, wait_ms_max INTEGER, wait_count INTEGER,
  run_ms_sum INTEGER, run_ms_max INTEGER, run_count INTEGER,
  completion_wait_ms_sum INTEGER NOT NULL DEFAULT 0,
  completion_after_claim_ms_sum INTEGER NOT NULL DEFAULT 0,
  completion_count INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (topic, hour)
);
```

`topics.list` queries tasks, pollers and declared topics in one database;
`monitor.snapshot` also reads hourly statistics. Key rows are internal to Create.
`first_owned_at` preserves the original claim when a reclaim replaces `owned_at`.

Own scans `tasks_pick` for the first available row per selected topic, then
compares at most 16 candidates by creation time and ID. The index
includes the lease expiry so held tasks can be filtered before fetching task
payloads. The claim may examine many held entries before finding available
work. Topics List aggregates every task in the domain using the same index
and reuses that aggregate for live topic names. See the README's
[scale guidance](../README.md#scale-guidance) for local measurements and
capacity planning.

A daily alarm drops Create key and poller rows older than 7 days and statistics
rows older than 30 days. The service never deletes tasks by itself; pruning is the
operator's job (§9).

### 7.3 Polling cost

Own accepts a bounded wait (§4.2). A client that uses none polls at once and
sleeps between polls. A client that waits holds one request open per poll, so
it picks up a new task within a round trip instead of after its sleep.

The cost to weigh is that a held request keeps the Durable Object awake and
billed for its duration. A domain that polls every 30 seconds is resident
either way; a domain whose only worker polls every ten minutes becomes
resident if it waits. Request counts substitute for sleep: one 30-second wait
makes the same number of requests as a 30-second poll, while a 20-second wait
makes more. Use `wait_seconds = 0` for a deliberately cold worker, and size
the wait to the polling cadence being replaced.

Waiters are held in memory, are capped per topic and per identity within a
topic, and are dropped when the object is evicted or the service deployed.
A dropped waiter is answered `empty` with `wait_refused` (§4.2), so it costs a
poll, not a task.

## 8. Blobs (R2)

Large outputs (packages over 300 MB, verify reports, logs) go to R2. A task
carries the blob's key, never a URL, because URLs expire before a reader may
get to them.

- Bucket `tasklease-blobs`, with keys `<D>/<yyyy-mm-dd>/<ULID>/<name>`,
  always built by the server (§4.10). A lifecycle rule deletes objects after
  7 days. A blob is a hand-off between machines, not an archive: anything
  worth keeping longer (a release build, say) is copied elsewhere by whoever
  receives it.
- Worker request bodies are capped (100 MB on the Free and Pro plans), so
  bytes never pass through the API. Uploads and downloads use the presigned
  URLs from `blob.put_url` and `blob.get_url` (§4.10, §4.11). A single
  presigned PUT covers the 2 GiB limit. A failed upload is retried with a new
  `put_url`, and the half-written key is left for the lifecycle rule.
- Every blob key's first segment is its encoded domain, and `get_url` checks
  that segment, so one domain's tokens never sign URLs for another domain's
  blobs.
- What may be uploaded is a profile decision. FluxShot forbids footage of any
  kind.

## 9. Operator CLI

```bash
tl topics [--domain D] [--glob 'verify/**']
tl tasks D verify/linux
tl read D verify/linux t_01J…
tl delete D verify/linux t_01J…
tl pollers D verify/linux
tl prune D --topic 'verify/**' --lease-older-than 3d
tl move D verify/linux/error t_01J… --to review/verify
tl identity add linux-1 --domain D --own 'verify/linux,build/linux' \
  --create 'verified/*,built/*' --read 'verify/**,build/**'
tl identity add mac-agents --domain D --own 'verified/mac-*,built/mac-*,advised/mac-*' \
  --create 'verify/*,build/*,advise' --read 'verify/*,build/*,advise'
tl identity rotate linux-1
tl identity revoke linux-1
tl identity list
tl whoami
tl monitor [--domain D] [--port 0] [--no-browser]
tl service deploy [--account-id ID] [--name NAME] [--dry-run] …
tl service status
tl topic declare verify/linux [--domain D] [--remove]
```

- `topics` without `--domain` calls `identity.whoami` and lists each of the
  caller's domains in turn.
- `topic declare` takes its domain from `--domain`, `TL_DOMAIN` or the config's
  `domain`, in that order. It requires an operator identity; `--remove` removes
  the declaration without deleting tasks.
- `service deploy` creates or upgrades the whole service in the operator's
  Cloudflare account from the installed package: the R2 bucket and its
  lifecycle rule, the Worker with its Durable Objects, secrets and address.
  It runs a pinned version of Cloudflare's wrangler, so the deploying
  machine, and only that one, needs Node.js. Its help text says how to sign
  in and how to get each Cloudflare identifier and secret. It prints a new
  admin token once, as soon as it is set. `service status` compares
  the deployed version with the installed one. The implementation design
  describes both.
- `monitor` serves a dashboard of the caller's domains on `127.0.0.1` and
  opens it in the browser. The page shows topics, queued and held tasks,
  pollers, the hourly statistics, and this machine's own pending requests
  and inbox, and refreshes every 30 seconds. `tl` calls
  `monitor.snapshot` on the page's behalf, so the token never reaches the
  browser. The local server answers only requests whose `Host` is
  `127.0.0.1` or `localhost` on its port, serves nothing but the dashboard
  and its read-only snapshot, and reuses a snapshot for up to 25 seconds so
  several open tabs do not multiply the load.

- `prune` removes tasks whose lease ran out longer ago than the given age and
  which have been owned at least once: abandoned work. With `--all` it also
  removes never-owned tasks (checking `max(created_at, lease_until)` against
  the cutoff). With `--dry-run` it previews matching per-topic counts without
  calling Delete.
- `move` re-posts a task elsewhere: a Consume by the operator, who may
  consume any live task (§3), into the target topic with the same data.
  Worker error records retain their wrapper; retrying work requires
  resubmitting valid original input through its requester or producer.
- `identity add` takes one flag per scope (§3), each a comma-separated list
  of topic globs:
  - `--own`: topics the identity may take tasks from (Own, then Renew and
    Consume). A worker gets its work topics; an agent host gets its reply
    topics, so its CLI can drain them. Each `own` glob also adds `create` on
    `<glob>/error`.
  - `--create`: topics it may post to (Create, and the new tasks of a
    Consume). A worker gets the reply topics; an agent host gets the request
    topics.
  - `--read`: topics it may list and read without taking anything.
  - `--operator`: may do anything in its domains.
- `identity` commands read the admin token from `TL_ADMIN_TOKEN`. Every
  other command uses the operator's identity token. `identity add` prints
  the new token once, and also lists the `<topic>/error` globs it added to
  `create` (§4.13).

## 10. Open questions

None at the moment. Decided:

- **Held requests**: Own may wait up to 30 seconds for a task
  (`wait_seconds`, §4.2); waiters are held in memory and bounded, and a wait
  keeps the domain resident (§7.3). Push to workers remains a non-goal (§1).
- **Blob retention**: 7 days (§8).
- **Access**: bearer tokens only (§3).
